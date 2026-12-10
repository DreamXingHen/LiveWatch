// Streams Windows process loopback as mono PCM on stdout.
// Build from the project root with x64 MinGW-w64:
// g++ -std=c++11 -O2 -static -municode -Wl,--dynamicbase,--high-entropy-va,--nxcompat scripts/process_audio.cpp -lole32 -luser32 -o vendor/process-audio.exe
#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0601
#include <windows.h>
#include <tlhelp32.h>
#include <audioclient.h>
#include <cstdio>
#include <map>
#include <memory>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

// Older MinGW headers lack the declarations for the async Core Audio API.
struct ActivateOperation : IUnknown {
    virtual HRESULT STDMETHODCALLTYPE GetActivateResult(HRESULT*, IUnknown**) = 0;
};
struct ActivateHandler : IUnknown {
    virtual HRESULT STDMETHODCALLTYPE ActivateCompleted(ActivateOperation*) = 0;
};

namespace {
const GUID HandlerId = {0x41d949ab, 0x9862, 0x444a, {0x80, 0xf6, 0xc2, 0x61, 0x33, 0x4d, 0xa5, 0xeb}};
const GUID AgileId = {0x94ea2b94, 0xe9cc, 0x49e0, {0xc0, 0xff, 0xee, 0x64, 0xca, 0x8f, 0x5b, 0x90}};

struct CloseHandleDeleter {
    void operator()(HANDLE handle) const { CloseHandle(handle); }
};
using Handle = std::unique_ptr<void, CloseHandleDeleter>;

struct ReleaseInterface {
    void operator()(IUnknown* value) const { value->Release(); }
};
template<class T> using ComPtr = std::unique_ptr<T, ReleaseInterface>;

void check(HRESULT result, const char* step) {
    if (FAILED(result)) {
        char message[160];
        std::snprintf(message, sizeof(message), "%s (0x%08lx)", step, static_cast<unsigned long>(result));
        throw std::runtime_error(message);
    }
}

class Activation final : public ActivateHandler {
public:
    Handle completed{CreateEventW(nullptr, TRUE, FALSE, nullptr)};
    HRESULT result = E_UNEXPECTED;
    ComPtr<IUnknown> audioInterface;

    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID id, void** value) override {
        *value = nullptr;
        if (id != __uuidof(IUnknown) && id != HandlerId && id != AgileId) return E_NOINTERFACE;
        *value = static_cast<ActivateHandler*>(this);
        AddRef();
        return S_OK;
    }

    ULONG STDMETHODCALLTYPE AddRef() override { return InterlockedIncrement(&references); }
    ULONG STDMETHODCALLTYPE Release() override {
        ULONG left = InterlockedDecrement(&references);
        if (!left) delete this;
        return left;
    }

    HRESULT STDMETHODCALLTYPE ActivateCompleted(ActivateOperation* operation) override {
        IUnknown* value = nullptr;
        HRESULT activation = E_UNEXPECTED;
        result = operation->GetActivateResult(&activation, &value);
        if (SUCCEEDED(result)) result = activation;
        audioInterface.reset(value);
        SetEvent(completed.get());
        return S_OK;
    }

private:
    LONG references = 1;
};

struct Process {
    std::wstring name;
    DWORD pid;
    DWORD parent;
};

using WindowTitles = std::map<DWORD, std::wstring>;

BOOL CALLBACK collectWindowOwner(HWND window, LPARAM data) {
    DWORD pid = 0;
    GetWindowThreadProcessId(window, &pid);
    if (!pid) return TRUE;
    auto& title = (*reinterpret_cast<WindowTitles*>(data))[pid];
    if (title.empty() && IsWindowVisible(window)) {
        wchar_t text[256];
        const int size = GetWindowTextW(window, text, sizeof(text) / sizeof(text[0]));
        title.assign(text, size);
        for (auto& character : title) {
            if (character < L' ' || character == L'\x85' || character == L'\u2028' || character == L'\u2029') {
                character = L' ';
            }
        }
    }
    return TRUE;
}

std::vector<Process> sessionProcesses(WindowTitles& windows) {
    DWORD session = 0;
    if (!ProcessIdToSessionId(GetCurrentProcessId(), &session)) throw std::runtime_error("Get session ID");
    std::vector<Process> processes;
    std::set<DWORD> known;
    HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snapshot != INVALID_HANDLE_VALUE) {
        Handle handle(snapshot);
        PROCESSENTRY32W entry = {};
        entry.dwSize = sizeof(entry);
        for (BOOL more = Process32FirstW(snapshot, &entry); more; more = Process32NextW(snapshot, &entry)) {
            DWORD processSession = 0;
            const DWORD pid = entry.th32ProcessID;
            if (pid != GetCurrentProcessId() && ProcessIdToSessionId(pid, &processSession) && processSession == session) {
                processes.push_back({entry.szExeFile, pid, entry.th32ParentProcessID});
                known.insert(pid);
            }
        }
    }

    // Include applications with windows on this desktop even when the process snapshot omits them.
    if (!EnumWindows(collectWindowOwner, reinterpret_cast<LPARAM>(&windows)) && processes.empty()) {
        throw std::runtime_error("List Windows applications");
    }
    for (const auto& window : windows) {
        const DWORD pid = window.first;
        if (known.count(pid)) continue;
        DWORD processSession = 0;
        if (!ProcessIdToSessionId(pid, &processSession) || processSession != session) continue;
        Handle process(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid));
        wchar_t path[1024];
        DWORD size = sizeof(path) / sizeof(path[0]);
        if (process && QueryFullProcessImageNameW(process.get(), 0, path, &size)) {
            std::wstring name(path, size);
            processes.push_back({name.substr(name.find_last_of(L'\\') + 1), pid, 0});
        }
    }
    return processes;
}

struct ImageNameLess {
    bool operator()(const std::wstring& left, const std::wstring& right) const {
        return _wcsicmp(left.c_str(), right.c_str()) < 0;
    }
};
using ApplicationRoots = std::map<std::wstring, std::vector<DWORD>, ImageNameLess>;

ApplicationRoots applicationRoots(const std::vector<Process>& processes) {
    std::map<DWORD, const Process*> byPid;
    for (const auto& process : processes) byPid.emplace(process.pid, &process);

    ApplicationRoots roots;
    for (const auto& process : processes) {
        const auto parent = byPid.find(process.parent);
        if (parent == byPid.end() || _wcsicmp(process.name.c_str(), parent->second->name.c_str()) != 0) {
            roots[process.name].push_back(process.pid);
        }
    }
    return roots;
}

DWORD selectApplication(const std::wstring& source, const ApplicationRoots& roots) {
    const auto byName = roots.find(source);
    if (byName != roots.end()) {
        if (byName->second.size() == 1) return byName->second.front();
        throw std::runtime_error("Multiple instances of this application are running. Refresh the list and select a PID.");
    }

    const std::wstring marker = L" [PID ";
    const auto suffix = source.find(marker);
    if (suffix == std::wstring::npos) return 0;
    const auto firstDigit = suffix + marker.size();
    const auto end = source.find(L']', firstDigit);
    if (end == std::wstring::npos || end == firstDigit ||
        source.find_first_not_of(L"0123456789", firstDigit) != end) {
        throw std::runtime_error("Invalid application selection. Refresh the list and select an application.");
    }
    const DWORD pid = std::stoul(source.substr(firstDigit, end - firstDigit));
    const auto selected = roots.find(source.substr(0, suffix));
    if (selected != roots.end()) {
        for (DWORD candidate : selected->second) {
            if (candidate == pid) return pid;
        }
    }
    throw std::runtime_error("Selected application instance is no longer running. Refresh the list and select it again.");
}

std::string utf8(const std::wstring& text) {
    const int size = WideCharToMultiByte(CP_UTF8, 0, text.data(), text.size(), nullptr, 0, nullptr, nullptr);
    std::string encoded(size, '\0');
    if (size) WideCharToMultiByte(CP_UTF8, 0, text.data(), text.size(), &encoded[0], size, nullptr, nullptr);
    return encoded;
}

void capture(DWORD pid, HANDLE target, DWORD rate, bool exclude) {
    HMODULE module = LoadLibraryExW(L"mmdevapi.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    using Activate = HRESULT (WINAPI*)(LPCWSTR, REFIID, PROPVARIANT*, ActivateHandler*, ActivateOperation**);
    auto address = module ? GetProcAddress(module, "ActivateAudioInterfaceAsync") : nullptr;
    auto activate = reinterpret_cast<Activate>(reinterpret_cast<void*>(address));
    if (!activate) throw std::runtime_error("Windows process loopback is unavailable");

    // AUDIOCLIENT_ACTIVATION_PARAMS: process loopback, target PID, mode for its process tree.
    DWORD parameters[] = {1, pid, exclude ? 1UL : 0UL};
    PROPVARIANT options = {};
    options.vt = VT_BLOB;
    options.blob.cbSize = sizeof(parameters);
    options.blob.pBlobData = reinterpret_cast<BYTE*>(parameters);
    ComPtr<Activation> callback(new Activation);
    if (!callback->completed) throw std::runtime_error("Create activation event");
    ActivateOperation* pending = nullptr;
    check(activate(L"VAD\\Process_Loopback", __uuidof(IAudioClient), &options, callback.get(), &pending),
          "Activate Windows process audio");
    ComPtr<ActivateOperation> operation(pending);
    if (WaitForSingleObject(callback->completed.get(), 5000) != WAIT_OBJECT_0) {
        throw std::runtime_error("Windows process audio activation timed out");
    }
    check(callback->result, "Open Windows process audio");
    IAudioClient* client = nullptr;
    check(callback->audioInterface->QueryInterface(__uuidof(IAudioClient), reinterpret_cast<void**>(&client)), "Get audio client");
    ComPtr<IAudioClient> audio(client);

    WAVEFORMATEX format = {WAVE_FORMAT_PCM, 1, rate, rate * 2, 2, 16, 0};
    constexpr DWORD autoConvertPcm = 0x80000000;
    check(audio->Initialize(AUDCLNT_SHAREMODE_SHARED,
          AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK | autoConvertPcm,
          0, 0, &format, nullptr), "Initialize process capture");
    IAudioCaptureClient* reader = nullptr;
    check(audio->GetService(__uuidof(IAudioCaptureClient), reinterpret_cast<void**>(&reader)), "Get capture client");
    ComPtr<IAudioCaptureClient> packets(reader);
    Handle ready(CreateEventW(nullptr, FALSE, FALSE, nullptr));
    if (!ready) throw std::runtime_error("Create audio event");
    check(audio->SetEventHandle(ready.get()), "Set audio event");
    check(audio->Start(), "Start Windows process capture");

    HANDLE events[] = {target, ready.get()};
    HANDLE output = GetStdHandle(STD_OUTPUT_HANDLE);
    std::vector<BYTE> silence;
    for (;;) {
        DWORD event = WaitForMultipleObjects(2, events, FALSE, INFINITE);
        if (event == WAIT_OBJECT_0) return;
        if (event != WAIT_OBJECT_0 + 1) throw std::runtime_error("Wait for Windows process audio");
        UINT32 frames = 0;
        check(packets->GetNextPacketSize(&frames), "Read audio packet size");
        while (frames) {
            BYTE* data = nullptr;
            DWORD flags = 0;
            check(packets->GetBuffer(&data, &frames, &flags, nullptr, nullptr), "Read process audio");
            const DWORD size = frames * format.nBlockAlign;
            if (flags & AUDCLNT_BUFFERFLAGS_SILENT) {
                silence.resize(size, 0);
                data = silence.data();
            }
            DWORD written = 0;
            const BOOL sent = !size || WriteFile(output, data, size, &written, nullptr);
            check(packets->ReleaseBuffer(frames), "Release audio packet");
            if (!sent || written != size) return;
            check(packets->GetNextPacketSize(&frames), "Read audio packet size");
        }
    }
}
} // namespace

int wmain(int argc, wchar_t** argv) {
    try {
        int arg = 1;
        DWORD rate = 16000;
        if (argc > 3 && std::wstring(argv[arg]) == L"--rate") {
            std::wstring value(argv[arg + 1]);
            if (value == L"48000") rate = 48000;
            else if (value != L"16000") throw std::runtime_error("Unsupported sample rate");
            arg += 2;
        }
        if (arg >= argc) throw std::runtime_error("Select --list, --system, --exclude PID, or a label from --list");
        const std::wstring source(argv[arg]);
        if (source == L"--list" && arg + 1 == argc) {
            WindowTitles windows;
            const auto roots = applicationRoots(sessionProcesses(windows));
            for (const auto& app : roots) {
                if (app.second.size() == 1) {
                    std::puts(utf8(app.first).c_str());
                    continue;
                }
                for (DWORD pid : app.second) {
                    std::wstring label = app.first + L" [PID " + std::to_wstring(pid) + L"]";
                    const auto window = windows.find(pid);
                    if (window != windows.end() && !window->second.empty()) label += L" \u00b7 " + window->second;
                    std::puts(utf8(label).c_str());
                }
            }
            return 0;
        }

        bool exclude = source == L"--system" || source == L"--exclude";
        DWORD pid = 0;
        if (source == L"--system" && arg + 1 == argc) {
            pid = GetCurrentProcessId();
        } else if (source == L"--exclude" && arg + 2 == argc) {
            const std::wstring value(argv[arg + 1]);
            if (value.empty() || value.find_first_not_of(L"0123456789") != std::wstring::npos) {
                throw std::runtime_error("Invalid process ID");
            }
            pid = std::stoul(value);
        } else if (!exclude && arg + 1 == argc) {
            WindowTitles windows;
            pid = selectApplication(source, applicationRoots(sessionProcesses(windows)));
        }
        if (!pid) throw std::runtime_error("Application is not running in this Windows session");
        Handle target(OpenProcess(SYNCHRONIZE, FALSE, pid));
        if (!target) throw std::runtime_error("Cannot access the selected application");
        check(CoInitializeEx(nullptr, COINIT_MULTITHREADED), "Initialize COM");
        capture(pid, target.get(), rate, exclude);
        CoUninitialize();
        return 0;
    } catch (const std::exception& error) {
        std::fprintf(stderr, "%s\n", error.what());
        return 1;
    }
}
