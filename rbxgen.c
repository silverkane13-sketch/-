#include <windows.h>
#include <direct.h>
#include <io.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <curl/curl.h>
#include <cjson/cJSON.h>

#define strncasecmp _strnicmp
#define strdup      _strdup

#define UA "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 " \
           "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
#define ROBUX_PAGE "https://www.roblox.com/upgrades/robux"
#define MAX_TX 24000L

typedef struct { char *p; size_t n; } buf_t;
typedef struct { char csrf[256]; char cookie[1024]; long status; } hdr_t;
typedef struct { char *cookie; char csrf[256]; char idem[40]; char ref[128]; } ctx_t;

static const struct { long robux; long pid; long cents; } TIERS[] = {
    {24000, 3247, 19999}, {11000, 3246, 9999}, {5250, 3245, 4999},
    {3625, 4747, 3499},   {2000, 3244, 1999},  {1500, 4745, 1499},
    {1000, 3243, 999},    {500, 3242, 499},    {270, 4759, 299},
};
#define NTIERS (sizeof TIERS / sizeof TIERS[0])

static const char *reason_text(int c) {
    static const char *t[] = {
        "", "Success", "AlreadyOwned", "ApplicationError", "EconomyDisabled",
        "InsufficientFunds", "InsufficientMembership", "InvalidTransaction",
        "NotAvailableInRobux", "NotForSale", "PriceChanged", "SaleExpired",
        "SupplyExausted", "ContentRatingRestricted", "UnknownBirthday",
        "AffiliateSalesDisabled", "BadAffiliateSaleProduct", "ExceptionOccurred",
        "IOSOnlyItem", "InvalidArguments", "TooManyPurchases", "Unauthorized",
        "AccountRestrictionsRestricted", "PendingTransactionAlreadyExists",
        "SaleUnavailableAtSaleLocation"};
    return (c > 0 && c < 25) ? t[c] : "Unknown";
}

static void isleep(int sec) { Sleep((DWORD)sec * 1000); }

static char *cookie_path(void) {
    static char p[MAX_PATH];
    const char *base = getenv("APPDATA");
    if (!base) base = getenv("USERPROFILE");
    if (!base) base = ".";
    char dir[MAX_PATH];
    snprintf(dir, sizeof dir, "%s\\rbxgen", base);
    _mkdir(dir);
    snprintf(p, sizeof p, "%s\\cookie.raw", dir);
    return p;
}

static char *cookie_load(void) {
    FILE *f = fopen(cookie_path(), "rb");
    if (!f) { fprintf(stderr, "no cookie at %s\n", cookie_path()); exit(1); }
    static char c[1024];
    size_t n = fread(c, 1, sizeof c - 1, f);
    fclose(f);
    while (n && (c[n-1] == '\n' || c[n-1] == '\r' || c[n-1] == ' ')) c[--n] = 0;
    if (!n) { fprintf(stderr, "empty cookie\n"); exit(1); }
    return c;
}

static void cookie_save(const char *c) {
    HANDLE h = CreateFileA(cookie_path(), GENERIC_WRITE, 0, NULL,
                           CREATE_ALWAYS, FILE_ATTRIBUTE_HIDDEN, NULL);
    if (h == INVALID_HANDLE_VALUE) return;
    DWORD w = 0;
    WriteFile(h, c, (DWORD)strlen(c), &w, NULL);
    CloseHandle(h);
}

static void uuid4(char *out) {
    unsigned int v[4];
    for (int i = 0; i < 4; i++) if (rand_s(&v[i])) v[i] = rand();
    unsigned char *b = (unsigned char *)v;
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    snprintf(out, 40,
        "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x",
        b[0],b[1],b[2],b[3],b[4],b[5],b[6],b[7],
        b[8],b[9],b[10],b[11],b[12],b[13],b[14],b[15]);
}

static size_t write_cb(char *d, size_t s, size_t n, void *u) {
    buf_t *b = u; size_t len = s * n;
    char *np = realloc(b->p, b->n + len + 1);
    if (!np) return 0;
    b->p = np; memcpy(b->p + b->n, d, len); b->n += len; b->p[b->n] = 0;
    return len;
}

static size_t hdr_cb(char *d, size_t s, size_t n, void *u) {
    hdr_t *h = u; size_t len = s * n;
    if (len > 13 && !strncasecmp(d, "x-csrf-token:", 13)) {
        char *v = d + 13; while (*v == ' ') v++;
        size_t l = strcspn(v, "\r\n");
        if (l && l < sizeof h->csrf) { memcpy(h->csrf, v, l); h->csrf[l] = 0; }
    } else if (len > 12 && !strncasecmp(d, "set-cookie:", 11)) {
        char *m = strstr(d, ".ROBLOSECURITY=");
        if (m) {
            m += 16;
            size_t l = strcspn(m, ";\r\n");
            if (l && l < sizeof h->cookie) { memcpy(h->cookie, m, l); h->cookie[l] = 0; }
        }
    }
    return len;
}

static long do_req(ctx_t *x, const char *method, const char *url,
                   const char *body, hdr_t *h, char **out) {
    CURL *c = curl_easy_init();
    if (!c) return -1;
    buf_t b = {0};
    struct curl_slist *hd = NULL;
    char ck[1200], ctf[300], idf[80], rf[200];

    snprintf(ck, sizeof ck, "Cookie: .ROBLOSECURITY=%s", x->cookie);
    hd = curl_slist_append(hd, ck);
    hd = curl_slist_append(hd, "Accept: application/json, text/plain, */*");
    hd = curl_slist_append(hd, "Content-Type: application/json");
    hd = curl_slist_append(hd, "Origin: https://www.roblox.com");
    if (x->ref[0]) { snprintf(rf, sizeof rf, "Referer: %s", x->ref);
                     hd = curl_slist_append(hd, rf); }
    if (x->csrf[0]) { snprintf(ctf, sizeof ctf, "X-CSRF-TOKEN: %s", x->csrf);
                      hd = curl_slist_append(hd, ctf); }
    if (x->idem[0]) { snprintf(idf, sizeof idf, "X-Roblox-Idempotency-Key: %s", x->idem);
                      hd = curl_slist_append(hd, idf); }

    memset(h, 0, sizeof *h);
    curl_easy_setopt(c, CURLOPT_URL, url);
    curl_easy_setopt(c, CURLOPT_USERAGENT, UA);
    curl_easy_setopt(c, CURLOPT_HTTPHEADER, hd);
    curl_easy_setopt(c, CURLOPT_WRITEFUNCTION, write_cb);
    curl_easy_setopt(c, CURLOPT_WRITEDATA, &b);
    curl_easy_setopt(c, CURLOPT_HEADERFUNCTION, hdr_cb);
    curl_easy_setopt(c, CURLOPT_HEADERDATA, h);
    curl_easy_setopt(c, CURLOPT_TIMEOUT, 30L);
    curl_easy_setopt(c, CURLOPT_FOLLOWLOCATION, 1L);
    if (!strcmp(method, "POST")) {
        curl_easy_setopt(c, CURLOPT_POST, 1L);
        curl_easy_setopt(c, CURLOPT_POSTFIELDS, body ? body : "");
    }
    CURLcode rc = curl_easy_perform(c);
    curl_easy_getinfo(c, CURLINFO_RESPONSE_CODE, &h->status);
    curl_slist_free_all(hd);
    curl_easy_cleanup(c);
    if (rc != CURLE_OK) { fprintf(stderr, "curl: %s\n", curl_easy_strerror(rc));
                          free(b.p); return -1; }

    if (h->cookie[0] && strcmp(h->cookie, x->cookie)) {
        strncpy(x->cookie, h->cookie, 1023);
        cookie_save(x->cookie);
        fprintf(stderr, "[+] cookie rotated\n");
    }
    if (h->csrf[0]) strncpy(x->csrf, h->csrf, sizeof x->csrf - 1);
    *out = b.p ? b.p : strdup("");
    return h->status;
}

static long api(ctx_t *x, const char *method, const char *url, const char *body,
                char **out) {
    hdr_t h;
    for (int i = 0; i < 3; i++) {
        long st = do_req(x, method, url, body, &h, out);
        if (st == 403 && h.csrf[0]) { free(*out); continue; }
        if (st == 401) {
            free(*out);
            char *ign = NULL;
            long rs = do_req(x, "POST", "https://auth.roblox.com/v1/session/refresh",
                             "", &h, &ign);
            free(ign);
            if (rs == 200) continue;
            fprintf(stderr, "session dead\n");
        }
        if (st == 429) { free(*out); isleep(3); continue; }
        return st;
    }
    return -1;
}

static int bootstrap(ctx_t *x) {
    char *html = NULL;
    snprintf(x->ref, sizeof x->ref, "https://www.roblox.com/");
    if (api(x, "GET", ROBUX_PAGE, NULL, &html) != 200) {
        fprintf(stderr, "robux page load failed\n"); free(html); return 1;
    }
    char *m = strstr(html, "name=\"csrf-token\"");
    if (m) {
        char *t = strstr(m, "data-token=\"");
        if (t) { t += 12; size_t l = strcspn(t, "\"");
                 if (l && l < sizeof x->csrf) { memcpy(x->csrf, t, l); x->csrf[l] = 0; } }
    }
    free(html);
    if (!x->csrf[0]) { fprintf(stderr, "csrf scrape failed\n"); return 1; }
    snprintf(x->ref, sizeof x->ref, ROBUX_PAGE);
    return 0;
}

static long get_uid(ctx_t *x) {
    char *r = NULL;
    if (api(x, "GET", "https://users.roblox.com/v1/users/authenticated", NULL, &r) != 200) {
        fprintf(stderr, "auth failed: %s\n", r); free(r); return -1;
    }
    cJSON *j = cJSON_Parse(r); free(r);
    if (!j) return -1;
    long id = (long)cJSON_GetObjectItem(j, "id")->valuedouble;
    printf("[i] account %s (%ld)\n", cJSON_GetObjectItem(j, "name")->valuestring, id);
    cJSON_Delete(j);
    return id;
}

static long get_balance(ctx_t *x, long uid) {
    char url[160], *r = NULL;
    snprintf(url, sizeof url, "https://economy.roblox.com/v1/users/%ld/currency", uid);
    if (api(x, "GET", url, NULL, &r) != 200) { free(r); return -1; }
    cJSON *j = cJSON_Parse(r); free(r);
    if (!j) return -1;
    long v = (long)cJSON_GetObjectItem(j, "robux")->valuedouble;
    cJSON_Delete(j);
    return v;
}

static int resolve(long total, long *robux, long *pid, int max) {
    int n = 0; long left = total;
    while (left > 0 && n < max) {
        if (left <= MAX_TX) {
            for (size_t i = 0; i < NTIERS; i++)
                if (TIERS[i].robux == left) {
                    robux[n] = TIERS[i].robux; pid[n++] = TIERS[i].pid; return n;
                }
        }
        long cap = left < MAX_TX ? left : MAX_TX;
        size_t pick = NTIERS;
        for (size_t i = 0; i < NTIERS; i++)
            if (TIERS[i].robux <= cap) { pick = i; break; }
        if (pick == NTIERS) {
            robux[n] = TIERS[NTIERS-1].robux; pid[n++] = TIERS[NTIERS-1].pid; return n;
        }
        robux[n] = TIERS[pick].robux; pid[n++] = TIERS[pick].pid;
        left -= TIERS[pick].robux;
    }
    return n;
}

static int buy_one(ctx_t *x, long robux, long pid) {
    char url[160], body[256], *r = NULL;
    snprintf(url, sizeof url, "https://economy.roblox.com/v1/products/%ld", pid);
    if (api(x, "GET", url, NULL, &r) != 200) {
        fprintf(stderr, "product %ld: %s\n", pid, r); free(r); return 1;
    }
    cJSON *j = cJSON_Parse(r); free(r);
    if (!j) return 1;
    cJSON *pr = cJSON_GetObjectItem(j, "expectedPrice");
    if (!pr) pr = cJSON_GetObjectItem(j, "price");
    cJSON *cu = cJSON_GetObjectItem(j, "currency");
    long price = pr ? (long)pr->valuedouble : 0;
    long cur = cu ? (long)cu->valuedouble : 1;
    cJSON_Delete(j);
    if (price <= 0) { fprintf(stderr, "no price for %ld\n", pid); return 1; }

    uuid4(x->idem);
    snprintf(body, sizeof body,
        "{\"expectedCurrency\":%ld,\"expectedPrice\":%ld,"
        "\"expectedSellerId\":1,\"saleLocationType\":\"Website\"}", cur, price);
    snprintf(url, sizeof url, "https://economy.roblox.com/v1/purchases/products/%ld", pid);
    long st = api(x, "POST", url, body, &r);
    if (st != 200) { fprintf(stderr, "%ld R$ HTTP %ld: %s\n", robux, st, r); free(r); return 1; }

    j = cJSON_Parse(r);
    cJSON *got = cJSON_GetObjectItem(j, "purchased");
    cJSON *div = cJSON_GetObjectItem(j, "showDivId");
    int ok = got && cJSON_IsTrue(got);
    if (ok) printf("[+] %ld R$ purchased\n", robux);
    else if (div) printf("[!] payment required -> "
        "https://www.roblox.com/upgrades/paymentmethods?ctx=robux&id=%ld\n", pid);
    else {
        cJSON *rs = cJSON_GetObjectItem(j, "reason");
        printf("[-] %ld R$ refused: %s\n", robux, rs ? reason_text(rs->valueint) : "unknown");
    }
    cJSON_Delete(j); free(r);
    return ok ? 0 : 1;
}

static int cmd_buy(ctx_t *x, long total, int assume_yes) {
    long robux[64], pid[64], cents = 0;
    int n = resolve(total, robux, pid, 64);
    if (!n) { fprintf(stderr, "nothing to buy\n"); return 2; }
    for (int i = 0; i < n; i++)
        for (size_t t = 0; t < NTIERS; t++)
            if (TIERS[t].robux == robux[i]) cents += TIERS[t].cents;

    printf("plan:");
    for (int i = 0; i < n; i++) printf(" %ldR$(#%ld)", robux[i], pid[i]);
    printf("\n%ld R$ for $%.2f across %d tx\n", total, cents / 100.0, n);

    if (!assume_yes) {
        printf("proceed? [y/N] "); fflush(stdout);
        char line[16];
        if (!fgets(line, sizeof line, stdin) || (line[0] != 'y' && line[0] != 'Y')) return 1;
    }

    if (bootstrap(x)) return 1;
    long uid = get_uid(x);
    if (uid < 0) return 1;
    long before = get_balance(x, uid);
    printf("[i] balance before: %ld\n", before);

    for (int i = 0; i < n; i++) {
        if (buy_one(x, robux[i], pid[i])) break;
        isleep(2);
    }
    for (int i = 0; i < 12; i++) {
        isleep(5);
        long after = get_balance(x, uid);
        if (after > before) {
            printf("[+] balance %ld -> %ld (delta +%ld)\n", before, after, after - before);
            return 0;
        }
    }
    printf("[!] no balance change yet\n");
    return 0;
}

static int cmd_payout(ctx_t *x, long gid, long uid, long amount) {
    char url[256], body[512], *r = NULL;
    snprintf(url, sizeof url, "https://groups.roblox.com/v1/groups/%ld/currency", gid);
    if (api(x, "GET", url, NULL, &r) != 200) { fprintf(stderr, "funds: %s\n", r); return 1; }
    cJSON *j = cJSON_Parse(r); free(r);
    if (!j) return 1;
    double funds = cJSON_GetObjectItem(j, "robux")->valuedouble;
    cJSON_Delete(j);
    printf("[i] group funds: %.0f\n", funds);
    if (amount > funds) { fprintf(stderr, "insufficient funds\n"); return 1; }

    snprintf(body, sizeof body,
        "{\"PayoutType\":\"FixedAmount\",\"Recipients\":[{\"recipientId\":%ld,"
        "\"recipientType\":\"User\",\"amount\":%ld}]}", uid, amount);
    snprintf(url, sizeof url, "https://groups.roblox.com/v1/groups/%ld/payouts", gid);
    long st = api(x, "POST", url, body, &r);
    printf("[%ld] %s\n", st, r); free(r);
    return st == 200 ? 0 : 1;
}

static int cmd_keepalive(ctx_t *x, int mins) {
    for (;;) {
        hdr_t h; char *r = NULL;
        long st = do_req(x, "POST", "https://auth.roblox.com/v1/session/refresh", "", &h, &r);
        printf("[%ld] refresh\n", st); fflush(stdout); free(r);
        isleep(mins * 60 + (rand() % 600));
    }
}

int main(int argc, char **argv) {
    SetConsoleOutputCP(CP_UTF8);
    curl_global_init(CURL_GLOBAL_DEFAULT);
    srand((unsigned)time(NULL));
    if (argc < 2) {
        fprintf(stderr,
          "usage:\n  rbxgen buy <robux> [-y]\n  rbxgen payout <gid> <uid> <amt>\n"
          "  rbxgen status | keepalive [min]\n");
        return 2;
    }
    ctx_t x = {0};
    snprintf(x.ref, sizeof x.ref, "https://www.roblox.com/");
    x.cookie = strdup(cookie_load());

    int rc;
    if (!strcmp(argv[1], "buy") && argc >= 3) {
        int yes = (argc >= 4 && (!strcmp(argv[3], "-y") || !strcmp(argv[3], "--yes")));
        rc = cmd_buy(&x, atol(argv[2]), yes);
    } else if (!strcmp(argv[1], "payout") && argc >= 5)
        rc = cmd_payout(&x, atol(argv[2]), atol(argv[3]), atol(argv[4]));
    else if (!strcmp(argv[1], "status")) {
        long uid = get_uid(&x);
        rc = uid < 0 ? 1 : (printf("robux: %ld\n", get_balance(&x, uid)), 0);
    } else if (!strcmp(argv[1], "keepalive"))
        rc = cmd_keepalive(&x, argc > 2 ? atoi(argv[2]) : 25);
    else { fprintf(stderr, "bad args\n"); rc = 2; }

    free(x.cookie);
    curl_global_cleanup();
    return rc;
}