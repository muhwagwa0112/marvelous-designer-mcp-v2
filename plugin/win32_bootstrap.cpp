// Installer-bound, one-wake WH_GETMESSAGE entry. No interpreter initialization,
// remote memory access, global hook, physical input, or caller-supplied Python source.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <aclapi.h>
#include <sddl.h>
#include <bcrypt.h>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
#include "bootstrap_binding.h" // Generated only by the product builder.
#ifdef MARVD_WITH_QT_STARTUP
#include <unordered_set>
#include <QtCore/QObject>
#include <QtCore/QString>
#include <QtCore/QThread>
#include <QtGui/QAction>
#include <QtWidgets/QApplication>
#include <QtWidgets/QAbstractButton>
#include <QtWidgets/QLabel>
#include <QtWidgets/QWidget>
#endif
#if defined(MARVD_OWNED_RECOVERY) && !defined(MARVD_WITH_QT_STARTUP)
#error MARVD_OWNED_RECOVERY requires the pinned Qt startup binding
#endif

static_assert(sizeof(void*) == 8, "The MD Python 3.11 host requires x64");
namespace {
enum Code : DWORD {
    OK, TRIGGER_CLEANUP_REQUIRED, HOST_MISMATCH = 10, CONTROL_NOT_OWNER_ONLY,
    GUI_THREAD_MISMATCH, TICKET_INVALID, PYTHON_DLL_UNAVAILABLE,
    PYTHON_NOT_INITIALIZED, PYTHON_ABI_MISMATCH, PYTHON_API_UNAVAILABLE,
    PYTHON_MAIN_THREAD_REQUIRED, WRAPPER_HASH_MISMATCH, WRAPPER_RAISED,
    DELIVERY_EXPIRED, PENDING, BUSY, WIN32_FAILED,
    QT_ACTION_UNAVAILABLE = 25, QT_HOST_MISMATCH = 26, QT_ACTION_AMBIGUOUS = 27,
    OWNED_RECOVERY_DISCARD_REFUSED = 28,
    MODAL_UNOBSERVED = 29, MODAL_NATIVE_WINDOW_UNOBSERVED = 30,
    CAPTION_UNOBSERVED = 31, NO_BUTTON_UNOBSERVED = 32, POST_DECISION_PENDING = 33
};
struct Status { DWORD size, state, code, winerror; };
struct WindowIdentity {
    DWORD pid = 0, tid = 0;
    HWND hwnd = nullptr;
    wchar_t class_name[256]{};
};
struct Control {
    DWORD magic, size, pid, tid;
    ULONGLONG created, hwnd, nonce[2], deadline;
    volatile LONG state; // 0 armed, 1 running, 2 complete, 3 cancelled
    DWORD code, winerror;
#ifdef MARVD_OWNED_RECOVERY
    wchar_t window_class[256]; // Exact class observed by the bound broker.
    ULONGLONG wake_hwnd; // Delivery target only; hwnd always remains the owned root.
#endif
};
constexpr DWORD MAGIC = 0x4d444231;
HMODULE self_module;
SRWLOCK client_lock = SRWLOCK_INIT;
HANDLE client_mapping, client_ticket;
Control* client_view;
HHOOK client_hook;
struct Handle {
    HANDLE value = INVALID_HANDLE_VALUE;
    ~Handle() { if (value != INVALID_HANDLE_VALUE && value) CloseHandle(value); }
};
struct Lock {
    Lock() { AcquireSRWLockExclusive(&client_lock); }
    ~Lock() { ReleaseSRWLockExclusive(&client_lock); }
};

bool owned_token(HANDLE process) {
    Handle token;
    if (!OpenProcessToken(process, TOKEN_QUERY, &token.value)) return false;
    DWORD length = 0;
    GetTokenInformation(token.value, TokenUser, nullptr, 0, &length);
    std::vector<BYTE> buffer(length);
    if (!length || !GetTokenInformation(token.value, TokenUser, buffer.data(), length, &length))
        return false;
    PSID expected = nullptr;
    if (!ConvertStringSidToSidW(OWNER_SID, &expected)) return false;
    bool same = EqualSid(reinterpret_cast<TOKEN_USER*>(buffer.data())->User.Sid, expected) != FALSE;
    LocalFree(expected);
    return same;
}

bool owner_only(HANDLE object, SE_OBJECT_TYPE object_type = SE_KERNEL_OBJECT) {
    PSID owner = nullptr, expected = nullptr;
    PACL acl = nullptr;
    PSECURITY_DESCRIPTOR descriptor = nullptr;
    if (GetSecurityInfo(object, object_type, OWNER_SECURITY_INFORMATION |
            DACL_SECURITY_INFORMATION, &owner, nullptr, &acl, nullptr, &descriptor) != ERROR_SUCCESS)
        return false;
    bool valid = ConvertStringSidToSidW(OWNER_SID, &expected) && owner && acl &&
        EqualSid(owner, expected) && acl->AceCount == 1;
    void* ace = nullptr;
    if (valid) {
        valid = GetAce(acl, 0, &ace) &&
            static_cast<ACE_HEADER*>(ace)->AceType == ACCESS_ALLOWED_ACE_TYPE &&
            EqualSid(&static_cast<ACCESS_ALLOWED_ACE*>(ace)->SidStart, expected);
    }
    if (expected) LocalFree(expected);
    LocalFree(descriptor);
    return valid;
}

std::string hash(const std::string& bytes, const std::string* key = nullptr) {
    BCRYPT_ALG_HANDLE algorithm = nullptr;
    BCRYPT_HASH_HANDLE digest = nullptr;
    BYTE result[32];
    if (BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, nullptr,
            key ? BCRYPT_ALG_HANDLE_HMAC_FLAG : 0) < 0) return {};
    auto status = BCryptCreateHash(algorithm, &digest, nullptr, 0,
        key ? reinterpret_cast<PUCHAR>(const_cast<char*>(key->data())) : nullptr,
        key ? static_cast<ULONG>(key->size()) : 0, 0);
    if (status >= 0) status = BCryptHashData(digest,
        reinterpret_cast<PUCHAR>(const_cast<char*>(bytes.data())), static_cast<ULONG>(bytes.size()), 0);
    if (status >= 0) status = BCryptFinishHash(digest, result, sizeof(result), 0);
    if (digest) BCryptDestroyHash(digest);
    BCryptCloseAlgorithmProvider(algorithm, 0);
    if (status < 0) return {};
    const char* hex = "0123456789abcdef";
    std::string output;
    for (BYTE b : result) { output += hex[b >> 4]; output += hex[b & 15]; }
    return output;
}

bool read_locked(const wchar_t* path, Handle& file, std::string& bytes, DWORD limit,
                 bool private_file = false) {
    file.value = CreateFileW(path, GENERIC_READ | READ_CONTROL, FILE_SHARE_READ, nullptr,
        OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
    if (file.value == INVALID_HANDLE_VALUE) return false;
    BY_HANDLE_FILE_INFORMATION info;
    LARGE_INTEGER length;
    if (!GetFileInformationByHandle(file.value, &info) ||
        info.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY) ||
        !GetFileSizeEx(file.value, &length) || length.QuadPart < 1 || length.QuadPart > limit ||
        (private_file && !owner_only(file.value, SE_FILE_OBJECT))) return false;
    wchar_t final_path[32768];
    DWORD n = GetFinalPathNameByHandleW(file.value, final_path, 32768, FILE_NAME_NORMALIZED);
    if (!n || n >= 32768 || _wcsicmp(final_path, (std::wstring(L"\\\\?\\") + path).c_str()))
        return false; // Also excludes substituted parent junctions and symlinks.
    bytes.resize(static_cast<size_t>(length.QuadPart));
    DWORD count;
    return ReadFile(file.value, bytes.data(), static_cast<DWORD>(bytes.size()), &count, nullptr) &&
        count == bytes.size();
}

bool pinned_file(const wchar_t* path, const char* expected, Handle& file, std::string& bytes) {
    // The installed MD executable is about 196 MiB; a 128 MiB cap rejected
    // the exact approved host before any hook could be installed.
    return read_locked(path, file, bytes, 512 * 1024 * 1024) && hash(bytes) == expected;
}

ULONGLONG ticks(FILETIME time) {
    return (static_cast<ULONGLONG>(time.dwHighDateTime) << 32) | time.dwLowDateTime;
}
std::string iso(ULONGLONG value) {
    FILETIME ft{static_cast<DWORD>(value), static_cast<DWORD>(value >> 32)};
    SYSTEMTIME st;
    if (!FileTimeToSystemTime(&ft, &st)) return {};
    char buffer[64];
    sprintf_s(buffer, "%04u-%02u-%02uT%02u:%02u:%02u", st.wYear, st.wMonth, st.wDay,
        st.wHour, st.wMinute, st.wSecond);
    std::string text(buffer);
    auto micro = (value % 10000000) / 10;
    if (micro) { sprintf_s(buffer, ".%06llu", micro); text += buffer; }
    return text + "+00:00";
}
ULONGLONG parse_iso(const std::string& value) {
    if (value.size() != 25 && value.size() != 32) return 0;
    unsigned y, mo, d, h, mi, s, micro = 0;
    if (sscanf_s(value.c_str(), "%4u-%2u-%2uT%2u:%2u:%2u", &y,&mo,&d,&h,&mi,&s) != 6)
        return 0;
    if (value.size() == 32 && sscanf_s(value.c_str() + 19, ".%6u", &micro) != 1) return 0;
    SYSTEMTIME st{static_cast<WORD>(y), static_cast<WORD>(mo), 0, static_cast<WORD>(d),
        static_cast<WORD>(h), static_cast<WORD>(mi), static_cast<WORD>(s), 0};
    FILETIME ft;
    if (micro > 999999 || !SystemTimeToFileTime(&st, &ft)) return 0;
    auto result = ticks(ft) + micro * 10;
    return iso(result) == value ? result : 0;
}

bool host_matches(DWORD pid, ULONGLONG created) {
    Handle process;
    process.value = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!process.value || !owned_token(GetCurrentProcess()) || !owned_token(process.value)) return false;
    DWORD ours, theirs, size = 32768;
    wchar_t path[32768];
    FILETIME start, exit, kernel, user;
    if (!ProcessIdToSessionId(GetCurrentProcessId(), &ours) ||
        !ProcessIdToSessionId(pid, &theirs) || ours != theirs ||
        !QueryFullProcessImageNameW(process.value, 0, path, &size) || _wcsicmp(path, MD_PATH) ||
        !GetProcessTimes(process.value, &start, &exit, &kernel, &user) || ticks(start) != created)
        return false;
    USHORT machine, native;
    if (!IsWow64Process2(process.value, &machine, &native) || machine != IMAGE_FILE_MACHINE_UNKNOWN ||
        native != IMAGE_FILE_MACHINE_AMD64) return false;
    Handle image;
    std::string bytes;
    return pinned_file(MD_PATH, MD_HASH, image, bytes);
}
bool observe_window(DWORD pid, DWORD tid, HWND hwnd, WindowIdentity& identity) {
    DWORD owner = 0;
    if (!(hwnd && GetWindowThreadProcessId(hwnd, &owner) == tid && owner == pid &&
        GetAncestor(hwnd, GA_ROOT) == hwnd && !GetWindow(hwnd, GW_OWNER) &&
        IsWindowVisible(hwnd) && GetClassNameW(hwnd, identity.class_name, 256) &&
        wcsncmp(identity.class_name, L"Qt", 2) == 0)) return false;
    identity.pid = pid; identity.tid = tid; identity.hwnd = hwnd;
    return true;
}
bool window_matches(const WindowIdentity& identity, bool require_enabled = true) {
    WindowIdentity observed;
    return observe_window(identity.pid, identity.tid, identity.hwnd, observed) &&
        !wcscmp(identity.class_name, observed.class_name) &&
        (!require_enabled || IsWindowEnabled(identity.hwnd));
}
bool gui_matches(DWORD pid, DWORD tid, HWND hwnd) {
    WindowIdentity identity;
    return observe_window(pid, tid, hwnd, identity) && IsWindowEnabled(hwnd);
}

#ifdef MARVD_OWNED_RECOVERY
// These numeric constants come only from the task-specific generated header.
// A PID alone, or a timestamp rounded to ISO microseconds, never grants recovery.
static_assert(OWNED_RECOVERY_PID != 0 && OWNED_RECOVERY_CREATED != 0,
    "Owned recovery requires an exact process creation FILETIME");
bool owned_recovery_matches(DWORD pid, ULONGLONG created) {
    return pid == OWNED_RECOVERY_PID && created == OWNED_RECOVERY_CREATED;
}
volatile LONG owned_recovery_attempted = 0;

bool owned_popup_matches(const Control& control, HWND popup) {
    WindowIdentity root;
    HWND root_hwnd = reinterpret_cast<HWND>(control.hwnd);
    if (!owned_recovery_matches(control.pid, control.created) ||
        !observe_window(control.pid, control.tid, root_hwnd, root) ||
        memcmp(root.class_name, control.window_class, sizeof(root.class_name)) ||
        IsWindowEnabled(root_hwnd)) return false;
    DWORD owner_pid = 0;
    wchar_t class_name[256]{};
    return popup && popup != root_hwnd &&
        GetWindowThreadProcessId(popup, &owner_pid) == control.tid && owner_pid == control.pid &&
        GetAncestor(popup, GA_ROOT) == popup && GetWindow(popup, GW_OWNER) == root_hwnd &&
        IsWindowVisible(popup) && IsWindowEnabled(popup) &&
        GetClassNameW(popup, class_name, 256) && wcsncmp(class_name, L"Qt", 2) == 0;
}
struct OwnedPopupSearch {
    const Control& control;
    HWND selected = nullptr;
    size_t visited = 0;
    bool exceeded = false, ambiguous = false;
};
BOOL CALLBACK collect_owned_popup(HWND hwnd, LPARAM parameter) {
    auto& search = *reinterpret_cast<OwnedPopupSearch*>(parameter);
    if (search.visited >= 32) {
        search.exceeded = true;
        return FALSE;
    }
    ++search.visited;
    if (owned_popup_matches(search.control, hwnd)) {
        if (search.selected) {
            search.ambiguous = true;
            return FALSE;
        }
        search.selected = hwnd;
    }
    return TRUE;
}
bool owned_popup_wake(const Control& control, HWND& popup) {
    OwnedPopupSearch search{control};
    if (!EnumThreadWindows(control.tid, collect_owned_popup, reinterpret_cast<LPARAM>(&search)) ||
        search.exceeded || search.ambiguous || !search.selected ||
        !owned_popup_matches(control, search.selected)) return false;
    popup = search.selected;
    return true;
}
#endif

std::wstring ticket_path(DWORD pid) {
    return std::wstring(SIDECAR_PATH) + L".bootstrap\\" + std::to_wstring(pid) + L".bootstrap-request.json";
}
std::string field(const std::string& raw, const char* key) {
    std::string marker = std::string("\"") + key + "\":\"";
    auto at = raw.find(marker);
    if (at == std::string::npos) return {};
    auto end = raw.find('"', at + marker.size());
    return end == std::string::npos ? "" : raw.substr(at + marker.size(), end - at - marker.size());
}
bool ticket_matches(const Control& control, Handle& file) {
    std::string raw, secret;
    Handle key, config;
    std::string config_bytes;
    if (!pinned_file(SIDECAR_PATH, SIDECAR_HASH, config, config_bytes) ||
        !read_locked(ticket_path(control.pid).c_str(), file, raw, 131072, true) ||
        !read_locked(SECRET_PATH, key, secret, 4096, true) || secret.size() < 32) return false;
    auto challenge = field(raw, "challenge"), expiry = field(raw, "expires_at");
    if (challenge.size() != 36) return false;
    for (size_t i = 0; i < challenge.size(); ++i) {
        bool hyphen = i == 8 || i == 13 || i == 18 || i == 23;
        if (hyphen ? challenge[i] != '-' :
            !(challenge[i] >= '0' && challenge[i] <= '9') &&
            !(challenge[i] >= 'a' && challenge[i] <= 'f')) return false;
    }
    FILETIME now;
    GetSystemTimeAsFileTime(&now);
    auto expires = parse_iso(expiry);
    if (expires <= ticks(now) || expires - ticks(now) > 600000000) return false;
    std::string prefix = "{\"bundle_id\":\"" + std::string(BUNDLE_ID) + "\",\"challenge\":\"" +
        challenge + "\",\"config_sha256\":\"" + CONFIG_HASH + "\",\"expires_at\":\"" + expiry +
        "\",\"kind\":\"bootstrap_only\",\"process\":{\"executable_identity\":\"" + MD_HASH +
        "\",\"pid\":" + std::to_string(control.pid) + ",\"process_created_at\":\"" +
        iso(control.created) + "\"},\"schema_version\":1";
    std::string suffix = ",\"wrapper_path\":" + std::string(WRAPPER_JSON) +
        ",\"wrapper_sha256\":\"" + WRAPPER_HASH + "\"}";
    auto signature = hash(prefix + suffix, &secret);
    return !signature.empty() && raw == prefix + ",\"signature\":\"" + signature + "\"" + suffix;
}

// Opaque CPython 3.11 objects; every API is resolved from the already-loaded MD DLL.
struct Object;
struct Python {
    HMODULE module;
#define API(ret, name, args) using name##_t = ret (__cdecl*) args; name##_t name = nullptr
    API(int, Py_IsInitialized, ()); API(const char*, Py_GetVersion, ());
    API(int, PyGILState_Ensure, ()); API(void, PyGILState_Release, (int));
    API(void, PyErr_Fetch, (Object**, Object**, Object**));
    API(void, PyErr_Restore, (Object*, Object*, Object*)); API(void, PyErr_Clear, ());
    API(int, PyErr_GivenExceptionMatches, (Object*, Object*));
    API(Object*, PyImport_ImportModule, (const char*));
    API(Object*, PyObject_CallMethod, (Object*, const char*, const char*, ...));
    API(Object*, PyObject_GetAttrString, (Object*, const char*));
    API(unsigned long long, PyLong_AsUnsignedLongLong, (Object*));
    API(long, PyLong_AsLong, (Object*)); API(unsigned long, PyThread_get_thread_ident, ());
    API(Object*, PyUnicode_FromWideChar, (const wchar_t*, intptr_t));
    API(wchar_t*, PyUnicode_AsWideCharString, (Object*, intptr_t*)); API(void, PyMem_Free, (void*));
    API(Object*, PyDict_New, ()); API(int, PyDict_SetItemString, (Object*, const char*, Object*));
    API(Object*, PyEval_GetBuiltins, ());
    API(Object*, Py_CompileStringExFlags, (const char*, const char*, int, void*, int));
    API(Object*, PyEval_EvalCode, (Object*, Object*, Object*)); API(void, Py_DecRef, (Object*));
#undef API
    bool resolve() {
#define LOAD(name) name = reinterpret_cast<name##_t>(GetProcAddress(module, #name)); if (!name) return false
        LOAD(Py_IsInitialized); LOAD(Py_GetVersion); LOAD(PyGILState_Ensure); LOAD(PyGILState_Release);
        LOAD(PyErr_Fetch); LOAD(PyErr_Restore); LOAD(PyErr_Clear); LOAD(PyErr_GivenExceptionMatches);
        LOAD(PyImport_ImportModule); LOAD(PyObject_CallMethod); LOAD(PyObject_GetAttrString);
        LOAD(PyLong_AsUnsignedLongLong); LOAD(PyLong_AsLong); LOAD(PyThread_get_thread_ident);
        LOAD(PyUnicode_FromWideChar); LOAD(PyUnicode_AsWideCharString); LOAD(PyMem_Free);
        LOAD(PyDict_New); LOAD(PyDict_SetItemString); LOAD(PyEval_GetBuiltins);
        LOAD(Py_CompileStringExFlags); LOAD(PyEval_EvalCode); LOAD(Py_DecRef);
#undef LOAD
        return true;
    }
    void drop(Object* object) { if (object) Py_DecRef(object); }
};

#ifdef MARVD_WITH_QT_STARTUP
bool pinned_loaded_module(const wchar_t* name, const wchar_t* expected_path,
                          const char* expected_hash, Handle& file) {
    HMODULE module = GetModuleHandleW(name); // Never load a Qt/Python DLL ourselves.
    wchar_t path[32768];
    DWORD length = module ? GetModuleFileNameW(module, path, 32768) : 0;
    std::string bytes;
    return length && length < 32768 && !_wcsicmp(path, expected_path) &&
        pinned_file(expected_path, expected_hash, file, bytes);
}

std::u16string action_title(const QString& text) {
    std::u16string title;
    for (qsizetype i = 0; i < text.size(); ++i) {
        // Bounds-checked element access avoids QString's exported empty DATA.
        char16_t value = text.at(i).unicode();
        if (value == u'&') {
            // A single ampersand is an accelerator; doubled ampersands are literal.
            if (i + 1 >= text.size() || text.at(i + 1).unicode() != u'&') continue;
            ++i;
        }
        title += value;
    }
    size_t first = 0, last = title.size();
    while (first < last && QChar(title[first]).isSpace()) ++first;
    while (last > first && QChar(title[last - 1]).isSpace()) --last;
    return title.substr(first, last - first); // Keep internal text and case exact.
}

#ifdef MARVD_OWNED_RECOVERY
Code discard_owned_recovery(const Control& control, const WindowIdentity& window) {
    if (!owned_recovery_matches(control.pid, control.created) ||
        control.pid != GetCurrentProcessId() || control.tid != GetCurrentThreadId() ||
        !window_matches(window, false) || IsWindowEnabled(window.hwnd) ||
        InterlockedCompareExchange(&owned_recovery_attempted, 1, 0) != 0)
        return OWNED_RECOVERY_DISCARD_REFUSED;

    // No Qt call is allowed before the already-loaded DLLs have been pinned.
    Handle core, gui, widgets;
    if (!pinned_loaded_module(L"Qt6Core.dll", QT_CORE_PATH, QT_CORE_HASH, core) ||
        !pinned_loaded_module(L"Qt6Gui.dll", QT_GUI_PATH, QT_GUI_HASH, gui) ||
        !pinned_loaded_module(L"Qt6Widgets.dll", QT_WIDGETS_PATH, QT_WIDGETS_HASH, widgets))
        return OWNED_RECOVERY_DISCARD_REFUSED;
    if (!QThread::isMainThread()) return OWNED_RECOVERY_DISCARD_REFUSED;
    QThread* thread = QThread::currentThread();
    if (!thread) return OWNED_RECOVERY_DISCARD_REFUSED;
    QWidget* active_modal = QApplication::activeModalWidget();
    QWidget* modal = active_modal;
    if (!modal) {
        // A custom TitleFrame need not appear in Qt's active-modal registry.
        // Lookup is restricted to the already-selected, compiled-scope wake HWND.
        if (control.wake_hwnd == control.hwnd) return MODAL_UNOBSERVED;
        if (!owned_popup_matches(control, reinterpret_cast<HWND>(control.wake_hwnd)))
            return OWNED_RECOVERY_DISCARD_REFUSED;
        modal = QWidget::find(static_cast<WId>(control.wake_hwnd));
        if (!modal) return MODAL_UNOBSERVED;
    }
    if (modal->thread() != thread || !modal->isVisible())
        return OWNED_RECOVERY_DISCARD_REFUSED;
    // MVDialog may be a non-native child of the native TitleFrame. window()
    // finds that existing window without creating a native handle via winId().
    QWidget* native_window = modal->window();
    if (!native_window) return MODAL_NATIVE_WINDOW_UNOBSERVED;
    if (native_window->thread() != thread) return OWNED_RECOVERY_DISCARD_REFUSED;
    HWND modal_hwnd = reinterpret_cast<HWND>(native_window->internalWinId());
    if (!modal_hwnd || !IsWindow(modal_hwnd)) return MODAL_NATIVE_WINDOW_UNOBSERVED;
    if (modal_hwnd == window.hwnd ||
        (control.wake_hwnd != control.hwnd &&
            control.wake_hwnd != reinterpret_cast<ULONGLONG>(modal_hwnd)) ||
        !owned_popup_matches(control, modal_hwnd))
        return OWNED_RECOVERY_DISCARD_REFUSED;

    // Inspect only this validated popup's bounded QObject tree, including the
    // TitleFrame's caption QLabel. In particular, never read
    // editable text, credential values, or the misleading MD root window title.
    constexpr size_t limit = 128;
    std::vector<QObject*> objects{native_window};
    std::unordered_set<QObject*> seen{native_window};
    size_t references = 1;
    bool caption_found = false;
    QAbstractButton* selected = nullptr;
    constexpr char16_t caption[] = u"Autosave Recovery";
    constexpr size_t caption_length = sizeof(caption) / sizeof(caption[0]) - 1;
    for (size_t index = 0; index < objects.size(); ++index) {
        if (GetTickCount64() > control.deadline) return OWNED_RECOVERY_DISCARD_REFUSED;
        QObject* object = objects[index];
        if (object->thread() != thread) return OWNED_RECOVERY_DISCARD_REFUSED;
        if (object->inherits("QLabel")) {
            const auto text = static_cast<QLabel*>(object)->text();
            if (text.size() == static_cast<qsizetype>(caption_length)) {
                bool exact = true;
                for (size_t i = 0; i < caption_length; ++i) {
                    if (text.at(static_cast<qsizetype>(i)).unicode() != caption[i]) {
                        exact = false;
                        break;
                    }
                }
                if (exact) caption_found = true;
            }
        }
        if (object->inherits("QAbstractButton")) {
            auto button = static_cast<QAbstractButton*>(object);
            if (button->isEnabled()) {
                const auto title = action_title(button->text());
                if (title == u"아니오" || title == u"아니요" || title == u"No") {
                    if (selected) return OWNED_RECOVERY_DISCARD_REFUSED;
                    selected = button;
                }
            }
        }
        const auto& children = object->children();
        if (children.size() > static_cast<qsizetype>(limit))
            return OWNED_RECOVERY_DISCARD_REFUSED;
        for (QObject* child : children) {
            if (!child) continue;
            if (references >= limit) return OWNED_RECOVERY_DISCARD_REFUSED;
            ++references;
            if (seen.insert(child).second) objects.push_back(child);
        }
    }
    if (!caption_found) return CAPTION_UNOBSERVED;
    if (!selected) return NO_BUTTON_UNOBSERVED;
    if (!selected->isEnabled() || !selected->isVisible() ||
        selected->signalsBlocked() || selected->thread() != thread ||
        !native_window->isAncestorOf(selected) || modal->window() != native_window ||
        QApplication::activeModalWidget() != active_modal ||
        native_window->internalWinId() != reinterpret_cast<WId>(modal_hwnd) ||
        !owned_popup_matches(control, modal_hwnd) ||
        !window_matches(window, false) || IsWindowEnabled(window.hwnd) ||
        !owned_recovery_matches(control.pid, control.created))
        return OWNED_RECOVERY_DISCARD_REFUSED;
    Handle fresh_ticket;
    if (!ticket_matches(control, fresh_ticket) || GetTickCount64() > control.deadline)
        return OWNED_RECOVERY_DISCARD_REFUSED;

    // Exactly one native Qt click; no input injection, event pumping, or retry.
    selected->click();
    // The clicked dialog may have deleted itself and its controls. Do not reuse them.
    if (QApplication::activeModalWidget() ||
        (IsWindow(modal_hwnd) && IsWindowVisible(modal_hwnd)) || !window_matches(window))
        return POST_DECISION_PENDING;
    return OK;
}
#endif

Code cold_qt_start(const Control& control) {
    // These handles pin the already-loaded host libraries through every Qt call,
    // including destruction of Qt return values. DELAYLOAD keeps the broker Qt-free.
    Handle core, gui, widgets;
    if (!pinned_loaded_module(L"Qt6Core.dll", QT_CORE_PATH, QT_CORE_HASH, core) ||
        !pinned_loaded_module(L"Qt6Gui.dll", QT_GUI_PATH, QT_GUI_HASH, gui) ||
        !pinned_loaded_module(L"Qt6Widgets.dll", QT_WIDGETS_PATH, QT_WIDGETS_HASH, widgets))
        return QT_HOST_MISMATCH;
    if (!QThread::isMainThread()) return QT_HOST_MISMATCH;
    QThread* thread = QThread::currentThread();
    if (!thread) return QT_HOST_MISMATCH;
    if (QApplication::activeModalWidget()) return QT_ACTION_UNAVAILABLE;

    // No application singleton DATA imports, meta-object casts, or widget creation.
    // Include widget-associated actions as well as QObject children, deduplicating
    // shared actions so they cannot be mistaken for multiple registrations.
    constexpr size_t limit = 50000;
    std::vector<QObject*> objects;
    std::unordered_set<QObject*> seen;
    size_t references = 0;
    auto enqueue = [&](QObject* object) {
        if (!object) return true;
        // Bound duplicate associations as well as unique descendants/actions.
        if (references >= limit) return false;
        ++references;
        if (!seen.insert(object).second) return true;
        objects.push_back(object);
        return true;
    };
    const auto roots = QApplication::allWidgets();
    if (roots.size() > static_cast<qsizetype>(limit)) return QT_ACTION_UNAVAILABLE;
    QWidget* owned_window = nullptr;
    for (QWidget* widget : roots) {
        if (!widget) continue;
        if (widget->thread() != thread) return QT_HOST_MISMATCH;
        if (widget->internalWinId() == static_cast<WId>(control.hwnd)) owned_window = widget;
        if (!enqueue(widget)) return QT_ACTION_UNAVAILABLE;
    }
    if (!owned_window) return QT_HOST_MISMATCH;
    const auto expected = action_title(QString::fromWCharArray(PLUGIN_TITLE));
    if (expected.empty()) return QT_ACTION_UNAVAILABLE;
    QAction* selected = nullptr;
    for (size_t index = 0; index < objects.size(); ++index) {
        if (GetTickCount64() > control.deadline) return DELIVERY_EXPIRED;
        QObject* object = objects[index];
        if (object->thread() != thread) return QT_HOST_MISMATCH;
        if (object->inherits("QAction")) {
            auto action = static_cast<QAction*>(object);
            if (action_title(action->text()) == expected) {
                if (selected) return QT_ACTION_AMBIGUOUS;
                selected = action;
            }
        }
        const auto& children = object->children();
        if (children.size() > static_cast<qsizetype>(limit)) return QT_ACTION_UNAVAILABLE;
        for (QObject* child : children) {
            if (!enqueue(child)) return QT_ACTION_UNAVAILABLE;
        }
        if (object->isWidgetType()) {
            const auto actions = static_cast<QWidget*>(object)->actions();
            if (actions.size() > static_cast<qsizetype>(limit)) return QT_ACTION_UNAVAILABLE;
            for (QAction* action : actions) {
                if (!enqueue(action)) return QT_ACTION_UNAVAILABLE;
            }
        }
    }
    if (!selected || !selected->isEnabled() || !selected->isVisible() ||
        selected->signalsBlocked() || QApplication::activeModalWidget())
        return QT_ACTION_UNAVAILABLE;
    if (!gui_matches(control.pid, control.tid, reinterpret_cast<HWND>(control.hwnd)))
        return GUI_THREAD_MISMATCH;
    Handle fresh_ticket;
    if (!ticket_matches(control, fresh_ticket)) return TICKET_INVALID;
    if (GetTickCount64() > control.deadline) return DELIVERY_EXPIRED;

    // The exact registered action runs MD's script manager and generated wrapper.
    // The bootstrap-only ticket remains locked: its unlink may raise after the
    // wrapper has installed its pump and written its receipt. Never replay it.
    selected->trigger();
    Python py{};
    py.module = GetModuleHandleW(L"python311.dll");
    if (!py.module) return PYTHON_DLL_UNAVAILABLE;
    Handle runtime;
    if (!pinned_loaded_module(L"python311.dll", PYTHON_PATH, PYTHON_HASH, runtime))
        return PYTHON_ABI_MISMATCH;
    py.Py_IsInitialized = reinterpret_cast<Python::Py_IsInitialized_t>(
        GetProcAddress(py.module, "Py_IsInitialized"));
    py.Py_GetVersion = reinterpret_cast<Python::Py_GetVersion_t>(
        GetProcAddress(py.module, "Py_GetVersion"));
    if (!py.Py_IsInitialized || !py.Py_GetVersion) return PYTHON_API_UNAVAILABLE;
    if (!py.Py_IsInitialized()) return PYTHON_NOT_INITIALIZED;
    if (strncmp(py.Py_GetVersion(), "3.11.", 5)) return PYTHON_ABI_MISMATCH;
    // Only the observer can authenticate a receipt and complete ticket cleanup.
    return TRIGGER_CLEANUP_REQUIRED;
}
#endif

Code execute(Control& control) {
    if (control.pid != GetCurrentProcessId() ||
        !host_matches(GetCurrentProcessId(), control.created)) return HOST_MISMATCH;
    WindowIdentity window;
    if (GetCurrentThreadId() != control.tid ||
        !observe_window(control.pid, control.tid, reinterpret_cast<HWND>(control.hwnd), window))
        return GUI_THREAD_MISMATCH;
#ifdef MARVD_OWNED_RECOVERY
    if (memcmp(window.class_name, control.window_class, sizeof(window.class_name)))
        return GUI_THREAD_MISMATCH;
#else
    if (!IsWindowEnabled(window.hwnd))
        return GUI_THREAD_MISMATCH;
#endif
    Handle ticket, wrapper, manifest, runtime;
    std::string source, bytes;
    if (!ticket_matches(control, ticket)) return TICKET_INVALID;
    if (!pinned_file(WRAPPER_PATH, WRAPPER_HASH, wrapper, source) ||
        !pinned_file(MANIFEST_PATH, MANIFEST_HASH, manifest, bytes)) return WRAPPER_HASH_MISMATCH;
    if (!window_matches(window, false)) return GUI_THREAD_MISMATCH;
    if (!IsWindowEnabled(window.hwnd)) {
#ifdef MARVD_OWNED_RECOVERY
        Code recovery = discard_owned_recovery(control, window);
        if (recovery != OK) return recovery;
#else
        return GUI_THREAD_MISMATCH;
#endif
    }
    Python py{};
    py.module = GetModuleHandleW(L"python311.dll");
#ifdef MARVD_WITH_QT_STARTUP
    if (!py.module) {
        // MD may load Python while triggering its script manager. Pin its expected
        // file now, then require the loaded module to match after the action.
        if (!pinned_file(PYTHON_PATH, PYTHON_HASH, runtime, bytes)) return PYTHON_ABI_MISMATCH;
        return cold_qt_start(control);
    }
#else
    if (!py.module) return PYTHON_DLL_UNAVAILABLE;
#endif
    wchar_t module_path[32768];
    if (!GetModuleFileNameW(py.module, module_path, 32768) || _wcsicmp(module_path, PYTHON_PATH) ||
        !pinned_file(PYTHON_PATH, PYTHON_HASH, runtime, bytes)) return PYTHON_ABI_MISMATCH;
    if (!py.resolve()) return PYTHON_API_UNAVAILABLE;
    if (!py.Py_IsInitialized()) {
#ifdef MARVD_WITH_QT_STARTUP
        return cold_qt_start(control);
#else
        return PYTHON_NOT_INITIALIZED;
#endif
    }
    if (strncmp(py.Py_GetVersion(), "3.11.", 5)) return PYTHON_ABI_MISMATCH;
    int gil = py.PyGILState_Ensure();
    Object *old_type = nullptr, *old_value = nullptr, *old_trace = nullptr;
    py.PyErr_Fetch(&old_type, &old_value, &old_trace);
    Code result = PYTHON_MAIN_THREAD_REQUIRED;
    Object* threading = py.PyImport_ImportModule("threading");
    Object* main = threading ? py.PyObject_CallMethod(threading, "main_thread", nullptr) : nullptr;
    Object* ident = main ? py.PyObject_GetAttrString(main, "ident") : nullptr;
    bool main_thread = ident && py.PyLong_AsUnsignedLongLong(ident) == py.PyThread_get_thread_ident();
    py.drop(ident); py.drop(main); py.drop(threading);
    if (main_thread && GetTickCount64() <= control.deadline) {
        // Re-authenticate after acquiring the GIL. The held challenge cannot disappear,
        // be replaced, or expire into ticket-free queue dispatch while main reads it.
        Handle fresh_ticket;
        if (!ticket_matches(control, fresh_ticket)) result = TICKET_INVALID;
        else {
            Object* globals = py.PyDict_New();
            Object* filename = py.PyUnicode_FromWideChar(WRAPPER_PATH, -1);
            Object* name = py.PyUnicode_FromWideChar(L"__marvd_native_bootstrap__", -1);
            bool ready = globals && filename && name &&
                py.PyDict_SetItemString(globals, "__file__", filename) == 0 &&
                py.PyDict_SetItemString(globals, "__name__", name) == 0 &&
                py.PyDict_SetItemString(globals, "__builtins__", py.PyEval_GetBuiltins()) == 0;
            Object* code = ready ? py.Py_CompileStringExFlags(source.c_str(), WRAPPER_UTF8,
                257 /* Py_file_input */, nullptr, -1) : nullptr;
            Object* returned = code ? py.PyEval_EvalCode(code, globals, globals) : nullptr;
            result = returned ? OK : WRAPPER_RAISED;
            if (!returned) {
                Object *type = nullptr, *value = nullptr, *trace = nullptr;
                py.PyErr_Fetch(&type, &value, &trace);
                auto permission = reinterpret_cast<Object**>(GetProcAddress(py.module, "PyExc_PermissionError"));
                Object* winerror = value ? py.PyObject_GetAttrString(value, "winerror") : nullptr;
                Object* failed_path = value ? py.PyObject_GetAttrString(value, "filename") : nullptr;
                wchar_t* path = failed_path ? py.PyUnicode_AsWideCharString(failed_path, nullptr) : nullptr;
                if (permission && type && py.PyErr_GivenExceptionMatches(type, *permission) &&
                    winerror && py.PyLong_AsLong(winerror) == ERROR_SHARING_VIOLATION && path &&
                    !_wcsicmp(path, ticket_path(control.pid).c_str())) result = TRIGGER_CLEANUP_REQUIRED;
                if (path) py.PyMem_Free(path);
                py.drop(failed_path); py.drop(winerror); py.drop(type); py.drop(value); py.drop(trace);
            }
            py.drop(returned); py.drop(code); py.drop(name); py.drop(filename); py.drop(globals);
        }
    } else if (main_thread) result = DELIVERY_EXPIRED;
    py.PyErr_Clear();
    py.PyErr_Restore(old_type, old_value, old_trace);
    py.PyGILState_Release(gil);
    return result;
}

std::wstring mapping_name(DWORD pid) {
    return std::wstring(L"Local\\MarvD.NativeBootstrap.") + BINDING_WIDE + L"." + std::to_wstring(pid);
}
UINT wake_message() {
    return RegisterWindowMessageW((std::wstring(L"MarvD.NativeBootstrap.Wake.") + BINDING_WIDE).c_str());
}
void dispose() {
    if (client_view) UnmapViewOfFile(client_view);
    if (client_mapping) CloseHandle(client_mapping);
    if (client_ticket) CloseHandle(client_ticket);
    client_mapping = client_ticket = nullptr;
    client_view = nullptr;
}
} // namespace

extern "C" __declspec(dllexport) const char* WINAPI MarvDBootstrapBinding() { return BINDING_ID; }

extern "C" __declspec(dllexport) LRESULT CALLBACK MarvDBootstrapHook(int code, WPARAM wp, LPARAM lp) {
    if (code != HC_ACTION || wp != PM_REMOVE || !lp) return CallNextHookEx(nullptr, code, wp, lp);
    MSG* message = reinterpret_cast<MSG*>(lp);
    UINT wake = wake_message();
    if (!wake || message->message != wake) return CallNextHookEx(nullptr, code, wp, lp);
    Handle mapping;
    mapping.value = OpenFileMappingW(FILE_MAP_READ | FILE_MAP_WRITE | READ_CONTROL, FALSE,
        mapping_name(GetCurrentProcessId()).c_str());
    if (!mapping.value || !owner_only(mapping.value)) return CallNextHookEx(nullptr, code, wp, lp);
    auto view = static_cast<Control*>(MapViewOfFile(mapping.value, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(Control)));
    if (!view) return CallNextHookEx(nullptr, code, wp, lp);
    if (view->magic == MAGIC && view->size == sizeof(Control) &&
        view->pid == GetCurrentProcessId() && view->tid == GetCurrentThreadId() &&
#ifdef MARVD_OWNED_RECOVERY
        view->wake_hwnd == reinterpret_cast<ULONGLONG>(message->hwnd) &&
#else
        view->hwnd == reinterpret_cast<ULONGLONG>(message->hwnd) &&
#endif
        view->nonce[0] == message->wParam && view->nonce[1] == static_cast<ULONGLONG>(message->lParam) &&
        InterlockedCompareExchange(&view->state, 1, 0) == 0) {
        message->message = WM_NULL; message->wParam = 0; message->lParam = 0;
        try {
#ifdef MARVD_OWNED_RECOVERY
            if (view->wake_hwnd != view->hwnd && !owned_popup_matches(*view, message->hwnd))
                view->code = OWNED_RECOVERY_DISCARD_REFUSED;
            else
#endif
            view->code = GetTickCount64() > view->deadline ? DELIVERY_EXPIRED : execute(*view);
            view->winerror = GetLastError();
        } catch (...) { view->code = WIN32_FAILED; view->winerror = ERROR_UNHANDLED_EXCEPTION; }
        InterlockedExchange(&view->state, 2);
    }
    UnmapViewOfFile(view);
    return CallNextHookEx(nullptr, code, wp, lp);
}

extern "C" __declspec(dllexport) DWORD WINAPI MarvDBootstrapBegin(
    DWORD pid, DWORD tid, HWND hwnd, ULONGLONG created, DWORD timeout_ms) {
    Lock lock;
    if (client_view) return BUSY;
    if (!pid || !tid || pid == GetCurrentProcessId() || timeout_ms < 1 || timeout_ms > 30000)
        return HOST_MISMATCH;
    if (!host_matches(pid, created)) return HOST_MISMATCH;
#ifdef MARVD_OWNED_RECOVERY
    WindowIdentity window;
    if (!observe_window(pid, tid, hwnd, window)) return GUI_THREAD_MISMATCH;
    if (!IsWindowEnabled(hwnd) && !owned_recovery_matches(pid, created))
        return OWNED_RECOVERY_DISCARD_REFUSED;
#else
    if (!gui_matches(pid, tid, hwnd)) return GUI_THREAD_MISMATCH;
#endif
    Control request{};
    request.magic = MAGIC; request.size = sizeof(Control); request.pid = pid; request.tid = tid;
    request.created = created; request.hwnd = reinterpret_cast<ULONGLONG>(hwnd);
    request.deadline = GetTickCount64() + timeout_ms; request.code = PENDING;
    HWND wake_hwnd = hwnd;
#ifdef MARVD_OWNED_RECOVERY
    memcpy(request.window_class, window.class_name, sizeof(request.window_class));
    request.wake_hwnd = request.hwnd;
#endif
    Handle ticket;
    if (!ticket_matches(request, ticket)) return TICKET_INVALID;
#ifdef MARVD_OWNED_RECOVERY
    if (!window_matches(window, false)) return GUI_THREAD_MISMATCH;
    if (!IsWindowEnabled(hwnd)) {
        // Only the compiled process grant can redirect the wake to one directly
        // owned, enabled Qt popup. The recovery decision still verifies the root.
        if (!owned_popup_wake(request, wake_hwnd)) return OWNED_RECOVERY_DISCARD_REFUSED;
        request.wake_hwnd = reinterpret_cast<ULONGLONG>(wake_hwnd);
    }
#endif
    if (BCryptGenRandom(nullptr, reinterpret_cast<PUCHAR>(request.nonce), sizeof(request.nonce),
            BCRYPT_USE_SYSTEM_PREFERRED_RNG) < 0) return WIN32_FAILED;
    PSECURITY_DESCRIPTOR sd = nullptr;
    std::wstring sddl = std::wstring(L"O:") + OWNER_SID + L"D:P(A;;GA;;;" + OWNER_SID + L")";
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl.c_str(), SDDL_REVISION_1,
            &sd, nullptr)) return CONTROL_NOT_OWNER_ONLY;
    SECURITY_ATTRIBUTES attributes{sizeof(attributes), sd, FALSE};
    client_mapping = CreateFileMappingW(INVALID_HANDLE_VALUE, &attributes, PAGE_READWRITE, 0,
        sizeof(Control), mapping_name(pid).c_str());
    DWORD mapping_error = GetLastError();
    LocalFree(sd);
    if (!client_mapping || mapping_error == ERROR_ALREADY_EXISTS || !owner_only(client_mapping)) {
        dispose(); return CONTROL_NOT_OWNER_ONLY;
    }
    client_view = static_cast<Control*>(MapViewOfFile(client_mapping, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(Control)));
    if (!client_view) { dispose(); return WIN32_FAILED; }
    *client_view = request;
    client_ticket = ticket.value; ticket.value = INVALID_HANDLE_VALUE;
    client_hook = SetWindowsHookExW(WH_GETMESSAGE, MarvDBootstrapHook, self_module, tid);
    if (!client_hook) { dispose(); return WIN32_FAILED; }
    UINT wake = wake_message();
    if (!wake || !PostMessageW(wake_hwnd, wake, request.nonce[0], static_cast<LPARAM>(request.nonce[1]))) {
        DWORD error = GetLastError();
        UnhookWindowsHookEx(client_hook); client_hook = nullptr; dispose(); SetLastError(error);
        return WIN32_FAILED;
    }
    return PENDING;
}

extern "C" __declspec(dllexport) DWORD WINAPI MarvDBootstrapObserve(Status* status) {
    Lock lock;
    if (!status || status->size != sizeof(Status) || !client_view) return HOST_MISMATCH;
    LONG state = InterlockedCompareExchange(&client_view->state, 0, 0);
    status->state = state;
    status->code = state == 2 ? client_view->code : PENDING;
    status->winerror = state == 2 ? client_view->winerror : 0;
    return OK;
}

extern "C" __declspec(dllexport) DWORD WINAPI MarvDBootstrapClose() {
    Lock lock;
    if (!client_view) return OK;
    if (client_hook) {
        if (!UnhookWindowsHookEx(client_hook)) return WIN32_FAILED;
        client_hook = nullptr;
    }
    if (InterlockedCompareExchange(&client_view->state, 3, 0) == 1) return BUSY;
    dispose();
    return OK;
}

BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) { self_module = instance; DisableThreadLibraryCalls(instance); }
    return TRUE;
}
