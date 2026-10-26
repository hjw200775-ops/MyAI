"""Windows notification-area icon and native balloon notifications.

All Win32 handles live on one daemon message-loop thread. Tk/database calls are
never made here. Callbacks enqueue desktop commands; NIN_BALLOONUSERCLICK opens
only the currently displayed balloon's conversation. No third-party dependency.
API: https://learn.microsoft.com/windows/win32/api/shellapi/nf-shellapi-shell_notifyiconw
"""
import ctypes as C
from ctypes import wintypes as W
import os
import queue
import threading


class GUID(C.Structure):
    _fields_=[('Data1',W.DWORD),('Data2',W.WORD),('Data3',W.WORD),('Data4',C.c_ubyte*8)]

class NotifyData(C.Structure):
    _fields_=[('cbSize',W.DWORD),('hWnd',W.HWND),('uID',W.UINT),('uFlags',W.UINT),
              ('uCallbackMessage',W.UINT),('hIcon',W.HICON),('szTip',W.WCHAR*128),
              ('dwState',W.DWORD),('dwStateMask',W.DWORD),('szInfo',W.WCHAR*256),
              ('uTimeoutOrVersion',W.UINT),('szInfoTitle',W.WCHAR*64),
              ('dwInfoFlags',W.DWORD),('guidItem',GUID),('hBalloonIcon',W.HICON)]


class WindowsTray:
    CALLBACK = 0x8001
    COMMAND = 0x8002

    def __init__(self, emit):
        self.emit=emit
        self.commands=queue.Queue()
        self.ready=threading.Event()
        self.stopping=threading.Event()
        self.alive=False
        self.hwnd=None
        self.thread=None
        self.paused=False
        self.notification_target=None
        self.u=None

    def start(self):
        if os.name!='nt':
            return False
        self.thread=threading.Thread(target=self._run,name='MyAI tray',daemon=True)
        self.thread.start()
        if not self.ready.wait(2):
            self.close()
        return self.alive

    def _post(self, command, value=None):
        if self.stopping.is_set() or not self.alive:
            return
        self.commands.put((command,value))
        if self.hwnd:
            self.u.PostMessageW(self.hwnd,self.COMMAND,0,0)

    def notify(self, conversation_id, message_id):
        self._post('notify',(conversation_id,message_id))

    def clear_notification(self):
        self._post('clear')

    def set_paused(self, paused):
        self._post('paused',paused)

    def close(self):
        self.stopping.set()
        if self.hwnd and self.u:
            self.u.PostMessageW(self.hwnd,0x0010,0,0)  # WM_CLOSE on owner thread
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout=2)

    def _bind(self):
        self.u=C.WinDLL('user32',use_last_error=True)
        self.s=C.WinDLL('shell32',use_last_error=True)
        self.k=C.WinDLL('kernel32',use_last_error=True)
        self.proc_type=C.WINFUNCTYPE(C.c_ssize_t,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
        proc_type=self.proc_type
        class WindowClass(C.Structure):
            _fields_=[('style',W.UINT),('lpfnWndProc',proc_type),('cbClsExtra',C.c_int),
                ('cbWndExtra',C.c_int),('hInstance',W.HINSTANCE),('hIcon',W.HICON),
                ('hCursor',W.HANDLE),('hbrBackground',W.HBRUSH),
                ('lpszMenuName',W.LPCWSTR),('lpszClassName',W.LPCWSTR)]
        self.WindowClass=WindowClass
        def bind(lib,name,restype,*args):
            f=getattr(lib,name);f.restype=restype;f.argtypes=args
        bind(self.k,'GetModuleHandleW',W.HMODULE,W.LPCWSTR)
        bind(self.u,'RegisterClassW',W.WORD,C.POINTER(WindowClass))
        bind(self.u,'UnregisterClassW',W.BOOL,W.LPCWSTR,W.HINSTANCE)
        bind(self.u,'CreateWindowExW',W.HWND,W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,
             C.c_int,C.c_int,C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,C.c_void_p)
        bind(self.u,'DefWindowProcW',C.c_ssize_t,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
        bind(self.u,'DestroyWindow',W.BOOL,W.HWND)
        bind(self.u,'IsWindow',W.BOOL,W.HWND)
        bind(self.u,'LoadIconW',W.HICON,W.HINSTANCE,C.c_void_p)
        bind(self.u,'RegisterWindowMessageW',W.UINT,W.LPCWSTR)
        bind(self.u,'PostMessageW',W.BOOL,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
        bind(self.u,'PostQuitMessage',None,C.c_int)
        bind(self.u,'GetMessageW',C.c_int,C.POINTER(W.MSG),W.HWND,W.UINT,W.UINT)
        bind(self.u,'TranslateMessage',W.BOOL,C.POINTER(W.MSG))
        bind(self.u,'DispatchMessageW',C.c_ssize_t,C.POINTER(W.MSG))
        bind(self.u,'CreatePopupMenu',W.HMENU)
        bind(self.u,'AppendMenuW',W.BOOL,W.HMENU,W.UINT,C.c_size_t,W.LPCWSTR)
        bind(self.u,'DestroyMenu',W.BOOL,W.HMENU)
        bind(self.u,'GetCursorPos',W.BOOL,C.POINTER(W.POINT))
        bind(self.u,'SetForegroundWindow',W.BOOL,W.HWND)
        bind(self.u,'TrackPopupMenu',W.UINT,W.HMENU,W.UINT,C.c_int,C.c_int,C.c_int,W.HWND,C.c_void_p)
        bind(self.s,'Shell_NotifyIconW',W.BOOL,W.DWORD,C.POINTER(NotifyData))

    def _data(self, flags):
        d=NotifyData();d.cbSize=C.sizeof(d);d.hWnd=self.hwnd;d.uID=1;d.uFlags=flags
        return d

    def _add_icon(self):
        d=self._data(1|2|4)  # NIF_MESSAGE | NIF_ICON | NIF_TIP
        d.uCallbackMessage=self.CALLBACK;d.hIcon=self.u.LoadIconW(None,C.c_void_p(32512))
        d.szTip='MyAI · 右键打开菜单'
        self.alive=bool(self.s.Shell_NotifyIconW(0,C.byref(d)))
        if not self.alive:
            self.emit('error',None)
        return self.alive

    def _menu(self):
        menu=self.u.CreatePopupMenu()
        if not menu:
            return
        try:
            for ident,label in ((1,'打开 MyAI'),(2,'恢复后台主动交流' if self.paused else '暂停后台主动交流'),(3,'退出 MyAI')):
                self.u.AppendMenuW(menu,0,ident,label)
            point=W.POINT();self.u.GetCursorPos(C.byref(point));self.u.SetForegroundWindow(self.hwnd)
            choice=self.u.TrackPopupMenu(menu,0x100|2,point.x,point.y,0,self.hwnd,None)
            if choice in (1,2,3) and not self.stopping.is_set():
                self.emit({1:'open',2:'toggle',3:'exit'}[choice],None)
            self.u.PostMessageW(self.hwnd,0,0,0)
        finally:
            self.u.DestroyMenu(menu)

    def _drain(self):
        while not self.stopping.is_set():
            try:
                command,value=self.commands.get_nowait()
            except queue.Empty:
                break
            if command=='paused':
                self.paused=bool(value)
            elif command=='clear':
                d=self._data(0x10);self.s.Shell_NotifyIconW(1,C.byref(d));self.notification_target=None
            elif command=='notify' and self.notification_target is None:
                # Never queue multiple indistinguishable balloon click callbacks.
                d=self._data(0x10|0x40)  # NIF_INFO | NIF_REALTIME
                d.szInfoTitle='MyAI · 新消息'
                d.szInfo='有一条新的主动消息，点击打开 MyAI。'
                d.dwInfoFlags=1|0x80  # NIIF_INFO | NIIF_RESPECT_QUIET_TIME
                if self.s.Shell_NotifyIconW(1,C.byref(d)):
                    self.notification_target=value
                else:
                    self.emit('error',None)

    def _dispatch(self, hwnd, message, wparam, lparam):
        if message==0x0010:
            self.u.DestroyWindow(hwnd);return 0
        if message==0x0002:
            self.u.PostQuitMessage(0);return 0
        if self.stopping.is_set():
            return self.u.DefWindowProcW(hwnd,message,wparam,lparam)
        if message==getattr(self,'taskbar_created',-1):
            self.notification_target=None;self._add_icon();return 0
        if message==self.COMMAND:
            self._drain();return 0
        if message==self.CALLBACK:
            event=lparam & 0xffff
            if event==0x0203:  # WM_LBUTTONDBLCLK
                self.emit('open',None)
            elif event in (0x0205,0x007b):  # WM_RBUTTONUP / WM_CONTEXTMENU
                self._menu()
            elif event==0x0405:  # NIN_BALLOONUSERCLICK
                target=self.notification_target;self.notification_target=None
                if target:
                    self.emit('open',target[0])
            elif event in (0x0403,0x0404):  # hide / timeout
                self.notification_target=None
            return 0
        return self.u.DefWindowProcW(hwnd,message,wparam,lparam)

    def _run(self):
        instance=None;name='MyAITray_'+str(id(self));registered=False
        try:
            self._bind()
            instance=self.k.GetModuleHandleW(None)
            def callback(hwnd,message,wparam,lparam):
                try:
                    return self._dispatch(hwnd,message,wparam,lparam)
                except Exception:
                    self.emit('error',None)
                    return self.u.DefWindowProcW(hwnd,message,wparam,lparam)
            self._callback=self.proc_type(callback)  # keep callback alive
            wc=self.WindowClass();wc.lpfnWndProc=self._callback;wc.hInstance=instance;wc.lpszClassName=name
            if not self.u.RegisterClassW(C.byref(wc)):
                raise OSError('tray class')
            registered=True
            self.taskbar_created=self.u.RegisterWindowMessageW('TaskbarCreated')
            self.hwnd=self.u.CreateWindowExW(0,name,'MyAI tray',0,0,0,0,0,None,None,instance,None)
            if not self.hwnd or self.stopping.is_set() or not self._add_icon():
                return
            self.ready.set()
            msg=W.MSG()
            while not self.stopping.is_set():
                code=self.u.GetMessageW(C.byref(msg),None,0,0)
                if code<=0:
                    break
                self.u.TranslateMessage(C.byref(msg));self.u.DispatchMessageW(C.byref(msg))
        except Exception:
            self.emit('error',None)
        finally:
            self.alive=False;self.ready.set()
            if self.hwnd and self.u:
                d=self._data(0);self.s.Shell_NotifyIconW(2,C.byref(d))
                if self.u.IsWindow(self.hwnd):
                    self.u.DestroyWindow(self.hwnd)
            self.hwnd=None;self.notification_target=None
            if registered:
                self.u.UnregisterClassW(name,instance)
