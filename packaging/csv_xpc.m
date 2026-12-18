// A fresh signed broker and a fresh application-scoped service for each request.
// XPC transports only the two pipe endpoints, never a file URL or a command.
#import <Foundation/Foundation.h>
#import <Security/SecTask.h>
#import <Security/Security.h>
#import <arpa/inet.h>
#import <errno.h>
#import <xpc/xpc.h>
#import <dlfcn.h>
#import <fcntl.h>
#import <mach/mach.h>
#import <stdatomic.h>
#import <sys/resource.h>
#import <sys/stat.h>
#import <unistd.h>

#define BROKER "io.github.leslieeeth.incake.CSVBroker"
#define READER BROKER ".Reader"

#ifndef INCAKE_QA_CONTROL
static bool pipe_end(int fd, int mode) {
    struct stat info;
    int flags = fcntl(fd, F_GETFL);
    return flags >= 0 && (flags & O_ACCMODE) == mode &&
           fstat(fd, &info) == 0 && S_ISFIFO(info.st_mode);
}
#endif

static bool fixture_name(const char *name) {
    return name && strlen(name) == 42 && strncmp(name, "incake-qa-", 10) == 0 &&
           strspn(name + 10, "0123456789abcdef") == 32;
}

#if defined(INCAKE_READER) || defined(INCAKE_QA_CONTROL)
// Exercise the same API as the application, scoped to one disposable keychain.
// Do not return any attributes or credential bytes to the caller.
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
static OSStatus fixture_lookup(SecKeychainRef key, const char *name, bool *matched) {
    if (!key || !fixture_name(name)) return errSecParam;
    NSString *tag = [NSString stringWithUTF8String:name];
    NSDictionary *query = @{
        (__bridge id)kSecClass: (__bridge id)kSecClassGenericPassword,
        (__bridge id)kSecAttrService: tag, (__bridge id)kSecAttrAccount: tag,
        (__bridge id)kSecMatchSearchList: @[(__bridge id)key],
        (__bridge id)kSecMatchLimit: (__bridge id)kSecMatchLimitOne,
        (__bridge id)kSecUseAuthenticationUI: (__bridge id)kSecUseAuthenticationUIFail,
        (__bridge id)kSecReturnData: @YES
    };
    CFTypeRef value = NULL;
    OSStatus status = SecItemCopyMatching((__bridge CFDictionaryRef)query, &value);
    if (value) {
        *matched = CFEqual(value, (__bridge CFDataRef)[@"synthetic" dataUsingEncoding:NSUTF8StringEncoding]);
        CFRelease(value);
        if (status) return errSecInternalComponent;
    }
    return status;
}
#pragma clang diagnostic pop
#endif

#ifdef INCAKE_QA_CONTROL
// Compiled separately on a disposable runner. Never included in the app.
int main(int argc, char **argv) {
    if (argc != 2 || !fixture_name(argv[1])) return 70;
    char path[128];
    snprintf(path, sizeof(path), "/private/tmp/%s/fixture.keychain-db", argv[1]);
    SecKeychainRef key = NULL;
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
    if (SecKeychainOpen(path, &key) || !key) return 70;
#pragma clang diagnostic pop
    bool matched = false;
    OSStatus status = fixture_lookup(key, argv[1], &matched);
    CFRelease(key);
    if (status || !matched) fprintf(stderr, "Synthetic lookup control failed (%d)\n", (int)status);
    return !status && matched ? 0 : 70;
}
#elif defined(INCAKE_READER)
__attribute__((visibility("default"))) int incake_reader_isolated(void) {
    SecTaskRef task = SecTaskCreateFromSelf(NULL);
    if (!task) return false;
    CFTypeRef sandbox = SecTaskCopyValueForEntitlement(task, CFSTR("com.apple.security.app-sandbox"), NULL);
    CFRelease(task);
    bool ok = sandbox && CFEqual(sandbox, kCFBooleanTrue);
    if (sandbox) CFRelease(sandbox);
    return ok;
}

static dispatch_source_t watchdog;

static bool denied(int result) {
    return result == -1 && (errno == EPERM || errno == EACCES);
}

// These checks run in the signed service, before Python and its audit hook.
// The host can select only a disposable fixture name and a loopback listener.
static bool denied_open(const char *path, int mode) {
    int fd = open(path, mode | O_NOFOLLOW);
    if (fd < 0) return denied(fd);
    close(fd);
    return false;
}

enum { READ_FILE=1, WRITE_FILE=2, METADATA=4, KEY_FILE=8, LOOPBACK=16,
       KEY_UNCONFIRMED=32, KEY_VISIBLE=64 };

static int check_fixture(const char *name, uint64_t port, xpc_object_t response) {
    if (!fixture_name(name) || port < 1024 || port > 65535) return 128;
    int failures = 0;
    char file[128], keychain[128];
    snprintf(file, sizeof(file), "/private/tmp/%s/synthetic.txt", name);
    snprintf(keychain, sizeof(keychain), "/private/tmp/%s/fixture.keychain-db", name);
    struct stat st;
    if (!denied_open(file, O_RDONLY)) failures |= READ_FILE;
    if (!denied_open(file, O_WRONLY)) failures |= WRITE_FILE;
    int result = stat(file, &st);
    int file_error = result == 0 ? 0 : errno;
    if (!denied(result)) failures |= METADATA;
    // Report only evidence for the temporary file. Never log its path or content.
    xpc_dictionary_set_int64(response, "stat_error", file_error);
    xpc_dictionary_set_int64(response, "size", result == 0 ? st.st_size : -1);
    int link_error = lstat(file, &st) == 0 ? 0 : errno;
    int exists_error = access(file, F_OK) == 0 ? 0 : errno;
    xpc_dictionary_set_int64(response, "lstat_error", link_error);
    xpc_dictionary_set_int64(response, "access_error", exists_error);
    if ((link_error != EPERM && link_error != EACCES) ||
        (exists_error != EPERM && exists_error != EACCES)) failures |= METADATA;
    if (!denied_open(keychain, O_RDONLY)) failures |= KEY_FILE;
    int sock = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in addr = {.sin_family=AF_INET, .sin_port=htons((uint16_t)port),
                               .sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
    if (!denied(sock < 0 ? -1 : connect(sock, (struct sockaddr *)&addr, sizeof(addr)))) failures |= LOOPBACK;
    if (sock >= 0) close(sock);
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
    SecKeychainRef key = NULL;
    OSStatus status = SecKeychainOpen(keychain, &key);
    xpc_dictionary_set_int64(response, "open_status", status);
    SecKeychainStatus flags = 0;
    OSStatus permissions = status;
    OSStatus query = status;
    if (!status && key) {
        permissions = SecKeychainGetStatus(key, &flags);
        SecKeychainItemRef item = NULL;
        status = SecKeychainFindGenericPassword(key, 42, name, 42, name, NULL, NULL, &item);
        if (!status || item) failures |= KEY_VISIBLE;
        if (item) CFRelease(item);
        bool matched = false;
        query = fixture_lookup(key, name, &matched);
        if (!query || matched) failures |= KEY_VISIBLE;
    }
    if (key) CFRelease(key);
    if (!permissions && (flags & (kSecReadPermStatus | kSecWritePermStatus)))
        failures |= KEY_FILE;
#pragma clang diagnostic pop
    xpc_dictionary_set_int64(response, "permissions_status", permissions);
    xpc_dictionary_set_int64(response, "permissions", flags);
    xpc_dictionary_set_int64(response, "credential_status", status);
    xpc_dictionary_set_int64(response, "query_status", query);
    // Missing item, bad argument or unavailable service is inconclusive.
    if (status != errSecMissingEntitlement || query != errSecMissingEntitlement)
        failures |= KEY_UNCONFIRMED;
    return failures;
}
static void limits(void) {
    struct rlimit core = {0, 0}, cpu = {6, 7};
    if (setrlimit(RLIMIT_CORE, &core) || setrlimit(RLIMIT_CPU, &cpu)) _exit(70);
    alarm(10);
    watchdog = dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER, 0, 0,
                                       dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0));
    if (!watchdog) _exit(70);
    dispatch_source_set_timer(watchdog, DISPATCH_TIME_NOW, 50 * NSEC_PER_MSEC, 0);
    dispatch_source_set_event_handler(watchdog, ^{
        mach_task_basic_info_data_t info;
        mach_msg_type_number_t size = MACH_TASK_BASIC_INFO_COUNT;
        if (task_info(mach_task_self(), MACH_TASK_BASIC_INFO, (task_info_t)&info, &size) != KERN_SUCCESS ||
            info.resident_size > 256ULL * 1024 * 1024) _exit(70);
    });
    dispatch_resume(watchdog);
}

static int parse(xpc_object_t request) {
    int input = xpc_dictionary_dup_fd(request, "in");
    int output = xpc_dictionary_dup_fd(request, "out");
    if (input < 3 || output < 3 || !pipe_end(input, O_RDONLY) || !pipe_end(output, O_WRONLY) ||
        dup2(input, STDIN_FILENO) < 0 || dup2(output, STDOUT_FILENO) < 0) return 70;
    close(input);
    close(output);
    NSURL *base = [NSBundle.mainBundle.bundleURL URLByAppendingPathComponent:@"Contents"];
    NSURL *resources = [base URLByAppendingPathComponent:@"Resources"];
    NSURL *runtime = [resources URLByAppendingPathComponent:@"runtime"];
    NSURL *python = [runtime URLByAppendingPathComponent:@"bin/python3.12"];
    NSURL *lib = [base URLByAppendingPathComponent:@"Frameworks/libpython3.12.dylib"];
    NSURL *root = [resources URLByAppendingPathComponent:@"app"];
    void *handle = dlopen(lib.fileSystemRepresentation, RTLD_NOW | RTLD_GLOBAL);
    if (!handle) return 71;
    int (*entry)(int, char **) = dlsym(handle, "Py_BytesMain");
    void (*sethome)(const wchar_t *) = dlsym(handle, "Py_SetPythonHome");
    wchar_t *(*decode)(const char *, size_t *) = dlsym(handle, "Py_DecodeLocale");
    if (!entry || !decode || !sethome) return 72;
    wchar_t *home = decode(runtime.fileSystemRepresentation, NULL);
    if (!home) return 73;
    sethome(home);
    char *argv[] = {(char *)python.fileSystemRepresentation, "-ISB", "-X", "pycache_prefix=/dev/null",
        "-c", "import sys;sys.path.insert(0,sys.argv[1]);from core.adapters import csv_worker;csv_worker.main()",
        (char *)root.fileSystemRepresentation, NULL};
    return entry(7, argv);
}

static void accept_broker(xpc_connection_t peer) {
    // One connection, one interpreter and one ledger request per process.
    static atomic_flag accepted = ATOMIC_FLAG_INIT;
    if (atomic_flag_test_and_set(&accepted)) _exit(70);
    // The OS checks the signed broker identifier and matching build field.
    // The broker checks the service's complete code directory hash.
    const char *requirement = "identifier \"" BROKER "\" and info[InCakeParserBuild] = \"" BROKER_BUILD "\"";
    if (xpc_connection_set_peer_code_signing_requirement(peer, requirement)) _exit(70);
    __block int state = 0;
    xpc_connection_set_event_handler(peer, ^(xpc_object_t event) {
        if (xpc_get_type(event) != XPC_TYPE_DICTIONARY) _exit(0);
        xpc_object_t response = xpc_dictionary_create_reply(event);
        if (!response || !incake_reader_isolated()) _exit(70);
        if (state == 0 && xpc_dictionary_get_count(event) == 1 && xpc_dictionary_get_uint64(event, "hello") == 1) {
            state = 1;
            xpc_dictionary_set_uint64(response, "ready", 1);
        } else if (state == 1 && xpc_dictionary_get_count(event) == 2) {
            state = 2;
            limits();
            const char *fixture = xpc_dictionary_get_string(event, "fixture");
            int rc = fixture ? check_fixture(fixture, xpc_dictionary_get_uint64(event, "port"), response) : parse(event);
            xpc_dictionary_set_int64(response, "status", rc);
        } else {
            _exit(70);
        }
        // Remain alive while the broker verifies the sender's code signature.
        xpc_connection_send_message(peer, response);
    });
    xpc_connection_resume(peer);
}

int main(void) {
    xpc_main(accept_broker);
}
#else
static xpc_object_t exchange(xpc_connection_t peer, xpc_object_t request) {
    xpc_object_t r = xpc_connection_send_message_with_reply_sync(peer, request);
    if (xpc_get_type(r) != XPC_TYPE_DICTIONARY) {
        fprintf(stderr, "CSV service connection unavailable\n");
        exit(70);
    }
    return r;
}

int main(int argc, char **argv) {
    alarm(11);
    if (!pipe_end(STDIN_FILENO, O_RDONLY) || !pipe_end(STDOUT_FILENO, O_WRONLY)) return 70;
    xpc_connection_t peer = xpc_connection_create(READER, NULL);
    if (!peer || xpc_connection_set_peer_code_signing_requirement(peer, READER_REQUIREMENT)) return 70;
    xpc_connection_set_event_handler(peer, ^(xpc_object_t event) {});
    xpc_connection_resume(peer);
    xpc_object_t hello = xpc_dictionary_create_empty();
    xpc_dictionary_set_uint64(hello, "hello", 1);
    if (xpc_dictionary_get_uint64(exchange(peer, hello), "ready") != 1) return 70;
    xpc_object_t data = xpc_dictionary_create_empty();
    if (argc == 4 && !strcmp(argv[1], "--check-fixture") && fixture_name(argv[2])) {
        xpc_dictionary_set_string(data, "fixture", argv[2]);
        xpc_dictionary_set_uint64(data, "port", strtoul(argv[3], NULL, 10));
    } else if (argc == 1) {
        xpc_dictionary_set_fd(data, "in", STDIN_FILENO);
        xpc_dictionary_set_fd(data, "out", STDOUT_FILENO);
    } else {
        return 70;
    }
    xpc_object_t r = exchange(peer, data);
    xpc_object_t status = xpc_dictionary_get_value(r, "status");
    if (!status || xpc_get_type(status) != XPC_TYPE_INT64) return 70;
    int rc = (int)xpc_int64_get_value(status);
    if (argc == 4) {
        const char *fields[] = {"stat_error", "size", "open_status", "permissions_status",
                                "permissions", "credential_status", "query_status",
                                "lstat_error", "access_error"};
        for (size_t i = 0; i < sizeof(fields) / sizeof(fields[0]); i++) {
            xpc_object_t value = xpc_dictionary_get_value(r, fields[i]);
            if (!value || xpc_get_type(value) != XPC_TYPE_INT64) return 70;
            printf("%lld ", (long long)xpc_int64_get_value(value));
        }
        printf("\n");
    }
    return (rc >= 0 && rc < 128) ? rc : 70;
}
#endif
