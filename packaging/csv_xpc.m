// A fresh signed broker and a fresh application-scoped service for each request.
// XPC transports only the two pipe endpoints, never a file URL or a command.
#import <Foundation/Foundation.h>
#import <Security/SecTask.h>
#import <Security/Security.h>
#import <arpa/inet.h>
#import <errno.h>
#import <xpc/xpc.h>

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

#ifdef INCAKE_QA_CONTROL
// Match core.secretbox_macos._query with a random QA-only account. Never
// query the user's default account or select a different keychain.
static NSDictionary *fixture_id(const char *name) {
    NSString *service = @"com.qingqing.ledger.secretbox.v1";
    return @{(__bridge id)kSecClass: (__bridge id)kSecClassGenericPassword,
             (__bridge id)kSecAttrService: service,
             (__bridge id)kSecAttrAccount: [service stringByAppendingFormat:@".%s", name],
             (__bridge id)kSecAttrSynchronizable: @NO};
}

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
static NSMutableDictionary *noninteractive(const char *name) {
    NSMutableDictionary *query = [fixture_id(name) mutableCopy];
    query[(__bridge id)kSecUseAuthenticationUI] = (__bridge id)kSecUseAuthenticationUIFail;
    return query;
}
#pragma clang diagnostic pop

static OSStatus fixture_lookup(const char *name, CFTypeRef *value) {
    NSMutableDictionary *query = noninteractive(name);
    query[(__bridge id)kSecMatchLimit] = (__bridge id)kSecMatchLimitOne;
    query[(__bridge id)kSecReturnData] = @YES;
    return SecItemCopyMatching((__bridge CFDictionaryRef)query, value);
}

// Keep the original challenge in memory across the XPC probe. Only the
// creating process removes the item, and only after a successful add.
static bool decrypt_control(const char *name, NSData *encrypted, NSData *plain) {
    CFTypeRef value = NULL;
    OSStatus status = fixture_lookup(name, &value);
    NSData *data = CFBridgingRelease(value);
    if (status || !data) return false;
    NSDictionary *attrs = @{
        (__bridge id)kSecAttrKeyType: (__bridge id)kSecAttrKeyTypeECSECPrimeRandom,
        (__bridge id)kSecAttrKeyClass: (__bridge id)kSecAttrKeyClassPrivate
    };
    SecKeyRef key = SecKeyCreateWithData((__bridge CFDataRef)data,
                                         (__bridge CFDictionaryRef)attrs, NULL);
    if (!key) return false;
    NSData *decoded = CFBridgingRelease(SecKeyCreateDecryptedData(key,
        kSecKeyAlgorithmECIESEncryptionCofactorX963SHA256AESGCM, (__bridge CFDataRef)encrypted, NULL));
    CFRelease(key);
    return [plain isEqualToData:decoded];
}

int main(int argc, char **argv) {
    if (argc != 2 || !fixture_name(argv[1])) return 70;
    const char *name = argv[1];
    NSDictionary *attrs = @{
        (__bridge id)kSecAttrKeyType: (__bridge id)kSecAttrKeyTypeECSECPrimeRandom,
        (__bridge id)kSecAttrKeySizeInBits: @256
    };
    SecKeyRef key = SecKeyCreateRandomKey((__bridge CFDictionaryRef)attrs, NULL);
    if (!key) return 70;
    NSData *raw = CFBridgingRelease(SecKeyCopyExternalRepresentation(key, NULL));
    SecKeyRef publicKey = SecKeyCopyPublicKey(key);
    CFRelease(key);
    if (!publicKey || !raw) return 70;
    NSData *plain = [NSUUID.UUID.UUIDString dataUsingEncoding:NSUTF8StringEncoding];
    NSData *encrypted = CFBridgingRelease(SecKeyCreateEncryptedData(publicKey,
        kSecKeyAlgorithmECIESEncryptionCofactorX963SHA256AESGCM, (__bridge CFDataRef)plain, NULL));
    CFRelease(publicKey);
    if (!encrypted) return 70;
    NSMutableDictionary *create = [fixture_id(name) mutableCopy];
    create[(__bridge id)kSecValueData] = raw;
    create[(__bridge id)kSecAttrLabel] = @"InCake QA synthetic";
    OSStatus added = SecItemAdd((__bridge CFDictionaryRef)create, NULL);
    if (added) { fprintf(stderr, "QA add failed (%d)\n", (int)added); return 70; }
    bool before = decrypt_control(name, encrypted, plain);
    if (before) { puts("ready"); fflush(stdout); }
    bool done = before && getchar() == '1';
    bool after = done && decrypt_control(name, encrypted, plain);
    OSStatus removed = SecItemDelete((__bridge CFDictionaryRef)noninteractive(name));
    fprintf(stderr, "QA decrypt before=%d after=%d cleanup=%d\n", before, after, (int)removed);
    return after && !removed ? 0 : 70;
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


// Diagnostic operations never receive statement bytes.
// The host can select only a disposable fixture name and a loopback listener.
static bool denied_open(const char *path, int mode) {
    int fd = open(path, mode | O_NOFOLLOW);
    if (fd < 0) return denied(fd);
    close(fd);
    return false;
}

#import <JavaScriptCore/JavaScriptCore.h>
#import <CommonCrypto/CommonDigest.h>

static NSString *digest(NSData *data) {
    unsigned char hash[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(data.bytes, (CC_LONG)data.length, hash);
    NSMutableString *s = [NSMutableString string];
    for (unsigned i=0; i<sizeof(hash); i++) [s appendFormat:@"%02x", hash[i]];
    return s;
}

static void release_bytes(void *bytes, void *context) { free(bytes); }
static JSValue *buffer(JSContext *js, NSData *data) {
    void *bytes = malloc(data.length ?: 1);
    if (!bytes) return nil;
    if (data.length) memcpy(bytes, data.bytes, data.length);
    JSValueRef exception = NULL;
    JSObjectRef object = JSObjectMakeArrayBufferWithBytesNoCopy(js.JSGlobalContextRef, bytes, data.length,
                                                              release_bytes, NULL, &exception);
    return exception || !object ? nil : [JSValue valueWithJSValueRef:object inContext:js];
}

// Only this static script executes in JavaScriptCore. No host objects are
// exposed. A request is copied as opaque bytes after module instantiation.
static JSContext *engine(NSURL *url) {
    NSData *module = [NSData dataWithContentsOfURL:url];
    if (!module || ![digest(module) isEqualToString:@MODULE_SHA]) return nil;
    JSContext *js = [JSContext new];
    JSValue *wasm = buffer(js, module);
    if (!wasm) return nil;
    JSValue *init = [js evaluateScript:
        @"(bytes => {"
         "function load(m){if(WebAssembly.Module.imports(m).length) throw Error('imports');"
         "return new WebAssembly.Instance(m).exports}"
         "const x=load(new WebAssembly.Module(bytes));"
         "if(!(x.memory instanceof WebAssembly.Memory)||typeof x.input!=='function'||typeof x.run!=='function')throw Error('abi');"
         "globalThis.parseBytes=b=>{"
         "const start=x.input()>>>0;new Uint8Array(x.memory.buffer,start,b.byteLength).set(new Uint8Array(b));"
         "const p=x.run(b.byteLength)>>>0;if(!p) throw Error('result');"
         "const n=new DataView(x.memory.buffer).getUint32(p,true);"
         "if(n<2||n>33554332)throw Error('size');"
         "return new Uint8Array(x.memory.buffer,p+4,n).slice().buffer};"
         "globalThis.testBoundary=()=>{"
         "let count=0;for(const name of ['stat','lstat','access','open','connect','SecItemCopyMatching','SecItemUpdate','SecItemDelete','proc_exec','path_filestat_get']){"
         "const tag=Array.from(name,c=>c.charCodeAt(0));"
         "const body=[1,3,101,110,118,tag.length,...tag,0,0];"
         "const m=new WebAssembly.Module(new Uint8Array([0,97,115,109,1,0,0,0,1,4,1,96,0,0,2,body.length,...body]));"
         "if(WebAssembly.Module.imports(m)[0].name!==name)throw Error('probe');"
         "try{load(m)}catch(e){if(e.message==='imports')count++}"
         "}return count};return true})"];
    if (js.exception || ![[init callWithArguments:@[wasm]] toBool] || js.exception) return nil;
    return js;
}

static int exchange_bytes(JSContext *js) {
    if (!js) return 71;
    printf("incake-csv/2 " MODULE_SHA "\n");
    fflush(stdout);
    NSMutableData *data = [NSMutableData data];
    uint8_t block[16384];
    ssize_t n;
    while ((n = read(STDIN_FILENO, block, sizeof(block))) > 0) {
        if (data.length + n > 6*1024*1024) return 70;
        [data appendBytes:block length:n];
    }
    if (n < 0 || !data.length) return 70;
    JSValue *arg = buffer(js, data);
    if (!arg) return 71;
    JSValue *answer = [js[@"parseBytes"] callWithArguments:@[arg]];
    if (js.exception || !answer.isObject) return 72;
    JSValueRef exception = NULL;
    JSObjectRef obj = JSValueToObject(js.JSGlobalContextRef, answer.JSValueRef, &exception);
    if (!obj || exception) return 72;
    size_t size = JSObjectGetArrayBufferByteLength(js.JSGlobalContextRef, obj, &exception);
    if (exception || size < 2 || size > 32*1024*1024-100) return 72;
    const uint8_t *bytes = JSObjectGetArrayBufferBytesPtr(js.JSGlobalContextRef, obj, &exception);
    if (exception || !bytes || *bytes!='{' || bytes[size-1]!='}') return 72;
    NSData *copy = [NSData dataWithBytes:bytes+1 length:size-1];
    printf("{\"request\":\"%s\",", digest(data).UTF8String);
    if (fwrite(copy.bytes, 1, copy.length, stdout) != copy.length || fflush(stdout)) return 73;
    return 0;
}

static JSContext *reader(void) {
    NSURL *url = [NSBundle.mainBundle URLForResource:@"reader" withExtension:@"wasm"];
    return url ? engine(url) : nil;
}

// The native shell retains macOS metadata visibility. Record it separately.
// No native file or keychain operation can be called from the parser.
static int check_fixture(const char *name, uint64_t port, xpc_object_t response) {
    if (!fixture_name(name) || port < 1024 || port > 65535) return 70;
    char file[128];
    snprintf(file, sizeof(file), "/private/tmp/%s/synthetic.txt", name);
    struct stat st;
    int rd = denied_open(file,O_RDONLY), wr = denied_open(file,O_WRONLY);
    int metadata = stat(file,&st) == 0;
    int sock = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in addr = {.sin_family=AF_INET, .sin_port=htons((uint16_t)port),
                               .sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
    int network = denied(sock < 0 ? -1 : connect(sock, (struct sockaddr *)&addr, sizeof(addr)));
    if (sock >= 0) close(sock);
    JSContext *js = reader();
    int blocked = [[js[@"testBoundary"] callWithArguments:@[]] toInt32];
    xpc_dictionary_set_int64(response,"read_denied",rd);
    xpc_dictionary_set_int64(response,"write_denied",wr);
    xpc_dictionary_set_int64(response,"network_denied",network);
    xpc_dictionary_set_int64(response,"native_stat",metadata);
    xpc_dictionary_set_int64(response,"blocked_imports",blocked);
    return rd && wr && network && !js.exception && blocked==10 ? 0 : 74;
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
    return exchange_bytes(reader());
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
        const char *fields[] = {"read_denied","write_denied","network_denied","native_stat","blocked_imports"};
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
