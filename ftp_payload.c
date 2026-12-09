/*
 * ps5-ftp-payload — een simpele FTP-server als PS5-payload (.elf)
 *
 * Draait op een gejailbreakte PS5 (Relapse/etaHEN, fw 7.00-13.60). Je stuurt
 * dit als ELF naar de loader (poort 9021). Daarna:
 *   - luistert hij op poort 1337 (FTP) en zet het hele bestandssysteem open;
 *   - zendt hij elke 2 sec een UDP-baken op de broadcast (poort 1338) uit,
 *     zodat ps5fs.py / ps5-discover.py de console automatisch vinden na reboot.
 *
 * Praat met de meegeleverde client ps5fs.py (LIST/RETR/STOR/CWD/MKD, passief).
 *
 * Alleen standaard BSD-sockets + POSIX. Compileert met de PS5 Payload SDK
 * (prospero-clang) én met gewone gcc op Linux (voor testen).
 */

#include <sys/types.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <dirent.h>
#include <fcntl.h>
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <errno.h>
#include <signal.h>

#ifndef FTP_PORT
#define FTP_PORT 1337
#endif
#ifndef BEACON_PORT
#define BEACON_PORT 1338
#endif
#define BEACON_MSG "PS5FS:" /* gevolgd door het FTP-poortnummer */

/* ------------------------------------------------------------------ */
/* kleine helpers                                                     */
/* ------------------------------------------------------------------ */
static void sendstr(int fd, const char *s) {
    write(fd, s, strlen(s));
}

static void sendf(int fd, const char *fmt, int n) {
    char buf[128];
    int len = snprintf(buf, sizeof buf, fmt, n);
    write(fd, buf, len);
}

/* lees 1 regel (tot \n) van de controleverbinding; strip \r\n */
static int readline(int fd, char *buf, int max) {
    int i = 0;
    char c;
    while (i < max - 1) {
        int r = read(fd, &c, 1);
        if (r <= 0) return (i > 0) ? i : -1;
        if (c == '\n') break;
        if (c != '\r') buf[i++] = c;
    }
    buf[i] = 0;
    return i;
}

/* voeg pad samen op basis van huidige dir; behandelt absoluut/".." simpel */
static void resolve(const char *cwd, const char *arg, char *out, int max) {
    if (!arg || !*arg) { snprintf(out, max, "%s", cwd); return; }
    if (arg[0] == '/') { snprintf(out, max, "%s", arg); }
    else if (strcmp(arg, "..") == 0) {
        snprintf(out, max, "%s", cwd);
        char *slash = strrchr(out, '/');
        if (slash && slash != out) *slash = 0;
        else strcpy(out, "/");
        return;
    } else {
        if (strcmp(cwd, "/") == 0) snprintf(out, max, "/%s", arg);
        else snprintf(out, max, "%s/%s", cwd, arg);
    }
    /* trailing slash weghalen (behalve root) */
    int l = strlen(out);
    while (l > 1 && out[l - 1] == '/') out[--l] = 0;
}

/* ------------------------------------------------------------------ */
/* passieve datapoort                                                 */
/* ------------------------------------------------------------------ */
/* opent een nieuwe luisterende socket op een vrije poort; geeft fd en
 * schrijft de poort in *port. Sluit de vorige pasv-socket als die er is. */
static int open_pasv(int *pasv_fd, int *port) {
    if (*pasv_fd >= 0) { close(*pasv_fd); *pasv_fd = -1; }
    int s = socket(AF_INET, SOCK_STREAM, 0);
    if (s < 0) return -1;
    int one = 1;
    setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    struct sockaddr_in a;
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_addr.s_addr = INADDR_ANY;
    a.sin_port = 0; /* kernel kiest vrije poort */
    if (bind(s, (struct sockaddr *)&a, sizeof a) < 0) { close(s); return -1; }
    if (listen(s, 1) < 0) { close(s); return -1; }
    socklen_t al = sizeof a;
    getsockname(s, (struct sockaddr *)&a, &al);
    *port = ntohs(a.sin_port);
    *pasv_fd = s;
    return s;
}

/* accepteer de dataverbinding die de client opzet */
static int accept_data(int pasv_fd) {
    struct sockaddr_in a;
    socklen_t al = sizeof a;
    return accept(pasv_fd, (struct sockaddr *)&a, &al);
}

/* ------------------------------------------------------------------ */
/* LIST (unix ls -l stijl, zodat de client het parseert)              */
/* ------------------------------------------------------------------ */
static void do_list(int data, const char *path, int names_only) {
    DIR *d = opendir(path);
    if (!d) return;
    struct dirent *e;
    char full[2048], line[2600];
    while ((e = readdir(d))) {
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
        if (names_only) {
            int l = snprintf(line, sizeof line, "%s\r\n", e->d_name);
            write(data, line, l);
            continue;
        }
        snprintf(full, sizeof full, "%s/%s", path, e->d_name);
        struct stat st;
        long size = 0;
        char type = '-';
        char perms[10] = "rwxr-xr-x";
        if (stat(full, &st) == 0) {
            size = (long)st.st_size;
            if (S_ISDIR(st.st_mode)) type = 'd';
        }
        /* 9 velden: perms links owner group size Mon DD HH:MM naam */
        int l = snprintf(line, sizeof line,
                         "%c%s 1 ps5 ps5 %ld Jan 01 00:00 %s\r\n",
                         type, perms, size, e->d_name);
        write(data, line, l);
    }
    closedir(d);
}

/* ------------------------------------------------------------------ */
/* RETR / STOR                                                        */
/* ------------------------------------------------------------------ */
static int do_retr(int data, const char *path) {
    int f = open(path, O_RDONLY);
    if (f < 0) return -1;
    char buf[65536];
    ssize_t n;
    while ((n = read(f, buf, sizeof buf)) > 0) {
        ssize_t off = 0;
        while (off < n) {
            ssize_t w = write(data, buf + off, n - off);
            if (w <= 0) { close(f); return -1; }
            off += w;
        }
    }
    close(f);
    return 0;
}

static int do_stor(int data, const char *path) {
    int f = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0777);
    if (f < 0) return -1;
    char buf[65536];
    ssize_t n;
    while ((n = read(data, buf, sizeof buf)) > 0) {
        ssize_t off = 0;
        while (off < n) {
            ssize_t w = write(f, buf + off, n - off);
            if (w <= 0) { close(f); return -1; }
            off += w;
        }
    }
    close(f);
    return 0;
}

/* ------------------------------------------------------------------ */
/* één FTP-sessie afhandelen                                          */
/* ------------------------------------------------------------------ */
static void handle_session(int ctl) {
    char cwd[1024] = "/";
    char cmd[2048], arg[2048], path[2048];
    int pasv_fd = -1, port = 0;

    /* IP van onze kant van de controleverbinding -> voor PASV-antwoord */
    struct sockaddr_in local;
    socklen_t ll = sizeof local;
    getsockname(ctl, (struct sockaddr *)&local, &ll);
    unsigned char *ip = (unsigned char *)&local.sin_addr.s_addr;

    sendstr(ctl, "220 ps5-ftp-payload ready\r\n");

    while (1) {
        int n = readline(ctl, cmd, sizeof cmd);
        if (n < 0) break;
        if (n == 0) continue;

        /* splits commando en argument */
        arg[0] = 0;
        char *sp = strchr(cmd, ' ');
        if (sp) { *sp = 0; snprintf(arg, sizeof arg, "%s", sp + 1); }
        /* commando naar uppercase */
        for (char *p = cmd; *p; p++) if (*p >= 'a' && *p <= 'z') *p -= 32;

        if (!strcmp(cmd, "USER")) {
            sendstr(ctl, "230 ok\r\n");
        } else if (!strcmp(cmd, "PASS")) {
            sendstr(ctl, "230 ok\r\n");
        } else if (!strcmp(cmd, "SYST")) {
            sendstr(ctl, "215 UNIX Type: L8\r\n");
        } else if (!strcmp(cmd, "FEAT")) {
            sendstr(ctl, "211-Features:\r\n PASV\r\n211 End\r\n");
        } else if (!strcmp(cmd, "OPTS")) {
            sendstr(ctl, "200 ok\r\n");
        } else if (!strcmp(cmd, "TYPE")) {
            sendstr(ctl, "200 ok\r\n");
        } else if (!strcmp(cmd, "PWD") || !strcmp(cmd, "XPWD")) {
            char r[1100];
            int l = snprintf(r, sizeof r, "257 \"%s\"\r\n", cwd);
            write(ctl, r, l);
        } else if (!strcmp(cmd, "CWD")) {
            resolve(cwd, arg, path, sizeof path);
            DIR *d = opendir(path);
            if (d) { closedir(d); snprintf(cwd, sizeof cwd, "%s", path);
                     sendstr(ctl, "250 ok\r\n"); }
            else sendstr(ctl, "550 no such dir\r\n");
        } else if (!strcmp(cmd, "CDUP")) {
            resolve(cwd, "..", path, sizeof path);
            snprintf(cwd, sizeof cwd, "%s", path);
            sendstr(ctl, "250 ok\r\n");
        } else if (!strcmp(cmd, "MLSD")) {
            /* niet ondersteund -> client valt terug op LIST */
            sendstr(ctl, "502 not implemented\r\n");
        } else if (!strcmp(cmd, "PASV")) {
            if (open_pasv(&pasv_fd, &port) < 0) {
                sendstr(ctl, "425 cannot open data\r\n");
            } else {
                char r[80];
                int l = snprintf(r, sizeof r,
                    "227 Entering Passive Mode (%d,%d,%d,%d,%d,%d)\r\n",
                    ip[0], ip[1], ip[2], ip[3], (port >> 8) & 0xff, port & 0xff);
                write(ctl, r, l);
            }
        } else if (!strcmp(cmd, "LIST") || !strcmp(cmd, "NLST")) {
            const char *target = (arg[0]) ? (resolve(cwd, arg, path, sizeof path), path) : cwd;
            int data = accept_data(pasv_fd);
            if (data < 0) { sendstr(ctl, "425 no data conn\r\n"); }
            else {
                sendstr(ctl, "150 here comes the listing\r\n");
                do_list(data, target, !strcmp(cmd, "NLST"));
                close(data);
                sendstr(ctl, "226 done\r\n");
            }
            if (pasv_fd >= 0) { close(pasv_fd); pasv_fd = -1; }
        } else if (!strcmp(cmd, "RETR")) {
            resolve(cwd, arg, path, sizeof path);
            int data = accept_data(pasv_fd);
            if (data < 0) { sendstr(ctl, "425 no data conn\r\n"); }
            else {
                sendstr(ctl, "150 opening file\r\n");
                int ok = do_retr(data, path);
                close(data);
                sendstr(ctl, ok == 0 ? "226 done\r\n" : "550 retr failed\r\n");
            }
            if (pasv_fd >= 0) { close(pasv_fd); pasv_fd = -1; }
        } else if (!strcmp(cmd, "STOR")) {
            resolve(cwd, arg, path, sizeof path);
            int data = accept_data(pasv_fd);
            if (data < 0) { sendstr(ctl, "425 no data conn\r\n"); }
            else {
                sendstr(ctl, "150 ready for data\r\n");
                int ok = do_stor(data, path);
                close(data);
                sendstr(ctl, ok == 0 ? "226 done\r\n" : "550 stor failed\r\n");
            }
            if (pasv_fd >= 0) { close(pasv_fd); pasv_fd = -1; }
        } else if (!strcmp(cmd, "MKD") || !strcmp(cmd, "XMKD")) {
            resolve(cwd, arg, path, sizeof path);
            if (mkdir(path, 0777) == 0 || errno == EEXIST) {
                char r[1100];
                int l = snprintf(r, sizeof r, "257 \"%s\"\r\n", path);
                write(ctl, r, l);
            } else sendstr(ctl, "550 mkdir failed\r\n");
        } else if (!strcmp(cmd, "SIZE")) {
            resolve(cwd, arg, path, sizeof path);
            struct stat st;
            if (stat(path, &st) == 0) sendf(ctl, "213 %d\r\n", (int)st.st_size);
            else sendstr(ctl, "550 no file\r\n");
        } else if (!strcmp(cmd, "DELE")) {
            resolve(cwd, arg, path, sizeof path);
            sendstr(ctl, unlink(path) == 0 ? "250 ok\r\n" : "550 fail\r\n");
        } else if (!strcmp(cmd, "RMD") || !strcmp(cmd, "XRMD")) {
            resolve(cwd, arg, path, sizeof path);
            sendstr(ctl, rmdir(path) == 0 ? "250 ok\r\n" : "550 fail\r\n");
        } else if (!strcmp(cmd, "NOOP")) {
            sendstr(ctl, "200 ok\r\n");
        } else if (!strcmp(cmd, "QUIT")) {
            sendstr(ctl, "221 bye\r\n");
            break;
        } else {
            sendstr(ctl, "502 unknown\r\n");
        }
    }
    if (pasv_fd >= 0) close(pasv_fd);
    close(ctl);
}

/* ------------------------------------------------------------------ */
/* UDP-baken: broadcast "PS5FS:1337" zodat de client ons vindt         */
/* ------------------------------------------------------------------ */
static void beacon_loop(void) {
    int s = socket(AF_INET, SOCK_DGRAM, 0);
    if (s < 0) return;
    int one = 1;
    setsockopt(s, SOL_SOCKET, SO_BROADCAST, &one, sizeof one);
    struct sockaddr_in a;
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_port = htons(BEACON_PORT);
    a.sin_addr.s_addr = htonl(INADDR_BROADCAST); /* 255.255.255.255 */
    char msg[32];
    snprintf(msg, sizeof msg, "%s%d", BEACON_MSG, FTP_PORT);
    while (1) {
        sendto(s, msg, strlen(msg), 0, (struct sockaddr *)&a, sizeof a);
        sleep(2);
    }
}

/* ------------------------------------------------------------------ */
int main(void) {
    signal(SIGPIPE, SIG_IGN); /* client die wegvalt mag ons niet doden */

    /* baken in een apart proces */
    pid_t pid = fork();
    if (pid == 0) { beacon_loop(); _exit(0); }

    int srv = socket(AF_INET, SOCK_STREAM, 0);
    if (srv < 0) return 1;
    int one = 1;
    setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    struct sockaddr_in a;
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_addr.s_addr = INADDR_ANY;
    a.sin_port = htons(FTP_PORT);
    if (bind(srv, (struct sockaddr *)&a, sizeof a) < 0) return 1;
    if (listen(srv, 4) < 0) return 1;

    while (1) {
        struct sockaddr_in c;
        socklen_t cl = sizeof c;
        int ctl = accept(srv, (struct sockaddr *)&c, &cl);
        if (ctl < 0) continue;
        /* elke sessie in een kindproces, zodat meerdere clients kunnen */
        pid_t p = fork();
        if (p == 0) { close(srv); handle_session(ctl); _exit(0); }
        close(ctl);
        while (waitpid(-1, NULL, WNOHANG) > 0) {} /* zombies opruimen */
    }
    return 0;
}
