"""Native Windows notification-area integration; no additional process."""
import sys
import ctypes as C
from ctypes import wintypes as W
import zlib
import pathlib
import subprocess
import threading
import queue
import winreg
import win32api
import win32con
import win32gui

CLASS = "AIUsageTrackerTrayWindow"
TITLE = "AI Usage Tracker"
CALLBACK = win32con.WM_APP + 1
SHOW = win32con.WM_APP + 2
UPDATE = win32con.WM_APP + 3
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "AI Usage Tracker"

def show_existing():
    hwnd = win32gui.FindWindow(CLASS, TITLE)
    if hwnd:
        win32gui.PostMessage(hwnd, SHOW, 0, 0)
        return True
    return False

def startup_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_NAME)
        return True
    except FileNotFoundError:
        return False

def set_startup(enabled, script):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            exe = pathlib.Path(sys.executable)
            windowless = exe.with_name("pythonw.exe")
            if windowless.exists():
                exe = windowless
            command = subprocess.list2cmdline([str(exe), "-B", str(pathlib.Path(script).resolve())])
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass

# Draw compact numeric icons directly, without an image library.
DIGITS = {
    "0":("111","101","101","101","111"), "1":("010","110","010","010","111"),
    "2":("111","001","111","100","111"), "3":("111","001","111","001","111"),
    "4":("101","101","111","001","001"), "5":("111","100","111","001","111"),
    "6":("111","100","111","101","111"), "7":("111","001","010","010","010"),
    "8":("111","101","111","101","111"), "9":("111","101","111","001","111"),
    "-":("000","000","111","000","000"),
}
class BitmapHeader(C.Structure):
    _fields_=[("size",W.DWORD),("width",W.LONG),("height",W.LONG),
              ("planes",W.WORD),("bits",W.WORD),("compression",W.DWORD),
              ("imageSize",W.DWORD),("xppm",W.LONG),("yppm",W.LONG),
              ("used",W.DWORD),("important",W.DWORD)]
class IconInfo(C.Structure):
    _fields_=[("isIcon",W.BOOL),("x",W.DWORD),("y",W.DWORD),("mask",W.HBITMAP),("color",W.HBITMAP)]
def numeric_icon(text, color, bg, font, label=''):
    # Native anti-aliased Windows font on transparent taskbar background.
    text=str(text)
    if text not in ("-","C5","CW","O5","OW") and not text.isdigit():text="-"
    text=text[:3]
    n=max(16,win32api.GetSystemMetrics(49))
    color=color.lstrip("#")
    try:rgb=tuple(int(color[i:i+2],16) for i in (0,2,4))
    except ValueError:rgb=(255,255,255)
    gdi=C.windll.gdi32;user=C.windll.user32
    gdi.CreateDIBSection.argtypes=[W.HDC,C.POINTER(BitmapHeader),W.UINT,C.POINTER(C.c_void_p),W.HANDLE,W.DWORD]
    gdi.CreateDIBSection.restype=W.HBITMAP
    gdi.CreateBitmap.argtypes=[C.c_int,C.c_int,W.UINT,W.UINT,C.c_void_p]
    gdi.CreateBitmap.restype=W.HBITMAP
    gdi.DeleteObject.argtypes=[W.HGDIOBJ]
    gdi.CreateCompatibleDC.argtypes=[W.HDC];gdi.CreateCompatibleDC.restype=W.HDC
    gdi.DeleteDC.argtypes=[W.HDC]
    gdi.SelectObject.argtypes=[W.HDC,W.HGDIOBJ];gdi.SelectObject.restype=W.HGDIOBJ
    gdi.CreateFontW.argtypes=[C.c_int]*5+[W.DWORD]*8+[W.LPCWSTR]
    gdi.CreateFontW.restype=W.HFONT
    gdi.SetBkMode.argtypes=[W.HDC,C.c_int]
    gdi.SetTextColor.argtypes=[W.HDC,W.DWORD]
    gdi.GetTextExtentPoint32W.argtypes=[W.HDC,W.LPCWSTR,C.c_int,C.POINTER(W.SIZE)]
    user.DrawTextW.argtypes=[W.HDC,W.LPCWSTR,C.c_int,C.POINTER(W.RECT),W.UINT]
    user.CreateIconIndirect.argtypes=[C.POINTER(IconInfo)];user.CreateIconIndirect.restype=W.HICON
    bi=BitmapHeader(C.sizeof(BitmapHeader),n,-n,1,32,0,n*n*4,0,0,0,0)
    bits=C.c_void_p();bitmap=gdi.CreateDIBSection(None,C.byref(bi),0,C.byref(bits),None,0)
    if not bitmap:raise OSError("Could not create tray bitmap")
    mask=dc=font_handle=oldfont=oldbitmap=None
    try:
        dc=gdi.CreateCompatibleDC(None)
        if not dc:raise OSError("Could not create tray drawing context")
        oldbitmap=gdi.SelectObject(dc,bitmap)
        C.memset(bits,0,n*n*4)
        gdi.SetBkMode(dc,1);gdi.SetTextColor(dc,0xffffff)
        def draw(value, top, bottom, height, weight):
            fh=None
            for h in range(height,3,-1):
                fh=gdi.CreateFontW(-h,0,0,0,weight,0,0,0,1,0,0,4,0,"Segoe UI")
                if not fh:raise OSError("Could not create tray font")
                prev=gdi.SelectObject(dc,fh)
                size=W.SIZE()
                gdi.GetTextExtentPoint32W(dc,value,len(value),C.byref(size))
                if size.cx<=n or h==4:break
                gdi.SelectObject(dc,prev);gdi.DeleteObject(fh);fh=None
            try:
                rect=W.RECT(0,top,n,bottom)
                user.DrawTextW(dc,value,len(value),C.byref(rect),0x0001|0x0004|0x0020|0x0800)
            finally:
                gdi.SelectObject(dc,prev);gdi.DeleteObject(fh)
        split=max(5,round(n*.38)) if label else 0
        if label:draw(label,0,split,max(5,split),400)
        draw(text,split,n,max(6,min(n-split,round(font*n/16))),700)
        gdi.GdiFlush()
        raw=C.string_at(bits,n*n*4)
        pixels=bytearray(n*n*4)
        stride=((n+15)//16)*2
        maskdata=bytearray(stride*n)
        for y in range(n):
            for x in range(n):
                i=(y*n+x)*4
                alpha=max(raw[i:i+3])
                pixels[i:i+4]=bytes((rgb[2]*alpha//255,rgb[1]*alpha//255,rgb[0]*alpha//255,alpha))
                if not alpha:maskdata[(n-1-y)*stride+x//8] |= 0x80>>(x%8)
        C.memmove(bits,bytes(pixels),len(pixels))
        # Restore the bitmap and font before handing the image to Windows.
        gdi.SelectObject(dc,oldfont);oldfont=None
        gdi.SelectObject(dc,oldbitmap);oldbitmap=None
        maskbits=C.create_string_buffer(bytes(maskdata))
        mask=gdi.CreateBitmap(n,n,1,1,maskbits)
        if not mask:raise OSError("Could not create transparent tray mask")
        icon=user.CreateIconIndirect(C.byref(IconInfo(True,0,0,mask,bitmap)))
        if not icon:raise OSError("Could not create tray icon")
        return icon
    finally:
        if dc and oldfont:gdi.SelectObject(dc,oldfont)
        if dc and oldbitmap:gdi.SelectObject(dc,oldbitmap)
        if font_handle:gdi.DeleteObject(font_handle)
        if dc:gdi.DeleteDC(dc)
        if mask:gdi.DeleteObject(mask)
        gdi.DeleteObject(bitmap)

def destroy_icon(icon):
    C.windll.user32.DestroyIcon.argtypes=[W.HICON]
    C.windll.user32.DestroyIcon(icon)

class Tray:
    def __init__(self, app):
        self.app = app
        self.closed = False
        self.ready = threading.Event()
        self.actions = queue.Queue()
        self.error = None
        self.hwnd = None
        self.icons = {}
        self.pending = queue.Queue()
        self.last_specs = None
        self.thread = threading.Thread(target=self.run, daemon=True, name="native-tray")
        self.thread.start()
        if not self.ready.wait(5):
            self.close()
            raise RuntimeError("Tray initialization timed out")
        if self.error:
            self.close()
            raise RuntimeError(self.error)

    def run(self):
        try:
            self.taskbar_created = win32gui.RegisterWindowMessage("TaskbarCreated")
            self.instance = win32api.GetModuleHandle(None)
            wc = win32gui.WNDCLASS()
            wc.hInstance = self.instance
            wc.lpszClassName = CLASS
            wc.lpfnWndProc = self.wndproc
            self.atom = win32gui.RegisterClass(wc)
            self.hwnd = win32gui.CreateWindow(self.atom, TITLE, 0, 0, 0, 0, 0, 0, 0, self.instance, None)
            self.sync_icons([])
            self.ready.set()
            if not self.closed:
                win32gui.PumpMessages()
        except Exception as exc:
            self.error = str(exc)
        finally:
            for ident in list(self.icons):
                self.remove_icon(ident)
            if self.hwnd and win32gui.IsWindow(self.hwnd):
                try:
                    win32gui.DestroyWindow(self.hwnd)
                except Exception:
                    pass
            if hasattr(self,"atom"):
                try:
                    win32gui.UnregisterClass(CLASS,self.instance)
                except Exception:
                    pass
            self.ready.set()

    def update_icons(self, specs):
        # Only send changes; the Windows message thread owns the icon handles.
        specs=tuple(specs)
        if specs == self.last_specs:return
        self.last_specs=specs
        self.pending.put(specs)
        if self.hwnd:win32gui.PostMessage(self.hwnd,UPDATE,0,0)

    def remove_icon(self, ident):
        nid,spec,owned=self.icons.pop(ident)
        try:win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE,nid)
        except Exception:pass
        if owned:destroy_icon(nid[5])

    def sync_icons(self, specs):
        # With no selected taskbar measurements keep one controls-only icon.
        desired={}
        for spec in reversed(specs):
            parts=spec[5].split(" / ",2)
            prefix=("C" if parts[0]=="Claude" else "O")+("5" if parts[2].startswith("5h:") else "W")
            # Separate icons reserve real notification-area space for both
            # label and value, avoiding unreadably compressed five-character icons.
            for item in ((spec[0]+":native-value",*spec[1:]),(spec[0]+":native-label",prefix,*spec[2:])):
                ident=(zlib.crc32(item[0].encode()) & 0x7fffffff) or 1
                while ident in desired:ident=(ident+1)&0x7fffffff or 1
                desired[ident]=item
        if not desired:desired[0]=None
        for ident in list(self.icons):
            if ident not in desired:self.remove_icon(ident)
        for ident,spec in desired.items():
            old=self.icons.get(ident)
            if old and old[1]==spec:continue
            owned=spec is not None
            icon=numeric_icon(spec[1],spec[2],spec[3],spec[4]) if owned else win32gui.LoadIcon(0,win32con.IDI_APPLICATION)
            tip=spec[5] if owned else TITLE
            nid=(self.hwnd,ident,win32gui.NIF_ICON|win32gui.NIF_MESSAGE|win32gui.NIF_TIP,CALLBACK,icon,tip[:127])
            try:
                win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY if old else win32gui.NIM_ADD,nid)
            except Exception:
                if owned:destroy_icon(icon)
                raise
            self.icons[ident]=(nid,spec,owned)
            if old and old[2]:destroy_icon(old[0][5])

    def wndproc(self, hwnd, msg, wparam, lparam):
        if msg == CALLBACK:
            if lparam == win32con.WM_LBUTTONUP:
                self.actions.put(2)
            elif lparam == win32con.WM_RBUTTONUP:
                self.popup()
            return 0
        if msg == SHOW:
            self.actions.put(2)
            return 0
        if msg == win32con.WM_CLOSE:
            win32gui.PostQuitMessage(0)
            return 0
        if msg == UPDATE:
            latest=None
            while True:
                try:latest=self.pending.get_nowait()
                except queue.Empty:break
            if latest is not None:
                try:self.sync_icons(latest)
                except Exception as exc:self.error=str(exc)
            return 0
        if msg == self.taskbar_created:
            for nid,_,_ in self.icons.values():
                try:win32gui.Shell_NotifyIcon(win32gui.NIM_ADD,nid)
                except Exception:pass
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    def commands(self):
        return [
            (1, "Hide toolbar" if self.app.widget_visible else "Show toolbar", self.app.toggle_widget),
            (2, "Settings / details", self.app.open_settings),
            (3, "Refresh now", self.app.refresh),
            (4, "Exit", self.app.exit_app),
        ]

    def invoke(self, command):
        # Called only on the main Tk thread.
        if command == 5:
            self.app.open_settings()
            return
        for ident, _, action in self.commands():
            if ident == command:
                action()
                return

    def drain(self):
        while not self.closed:
            try:
                command = self.actions.get_nowait()
            except queue.Empty:
                break
            self.invoke(command)

    def popup(self):
        if self.closed:
            return
        menu = win32gui.CreatePopupMenu()
        command = 0
        try:
            for ident, label, _ in self.commands():
                if ident == 4:
                    win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
                win32gui.AppendMenu(menu, win32con.MF_STRING, ident, label)
            x, y = win32gui.GetCursorPos()
            try:
                win32gui.SetForegroundWindow(self.hwnd)
            except Exception:
                pass
            command = win32gui.TrackPopupMenu(menu, win32con.TPM_RETURNCMD | win32con.TPM_RIGHTBUTTON,
                                             x, y, 0, self.hwnd, None)
        finally:
            win32gui.DestroyMenu(menu)
        if not self.closed:
            win32gui.PostMessage(self.hwnd, win32con.WM_NULL, 0, 0)
        if command:
            self.actions.put(command)

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.hwnd:
            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_CANCELMODE, 0, 0)
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass
        if threading.current_thread() is not self.thread:
            self.thread.join(timeout=3)
