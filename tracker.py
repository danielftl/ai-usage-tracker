"""AI Usage Tracker: native Tk UI, provider read-only quota requests."""
import ctypes as C
from ctypes import wintypes as W
import datetime as dt
import json, os, pathlib, queue, re, subprocess, sys, threading, time, uuid
import tkinter as tk
import webbrowser
import tempfile, winreg
from urllib.parse import urlsplit
from tray import Tray, show_existing, startup_enabled, set_startup
from tkinter import ttk, colorchooser, simpledialog, messagebox

ROOT = pathlib.Path(os.environ["LOCALAPPDATA"]) / "AI Usage Tracker"
ROOT.mkdir(exist_ok=True)
CONFIG = ROOT / "settings.json"
BROWSER_ROOT = pathlib.Path.home() / "Documents" / "Codex" / "browser-profiles" / "AI Usage Tracker"
PROVIDERS = {"Claude": "https://claude.ai", "Codex": "https://chatgpt.com"}
DEFAULT = {"font": 17, "fg": "#ffffff", "bg": "#252831", "minutes": 5, "top": True,
           "accounts": {"Claude": [], "Codex": [{"id":"local-codex","name":"Existing Codex login","kind":"cli"}]},
           "selected": {"Claude": "", "Codex": "local-codex"}, "position": None}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
AUTHOR_URL = "https://www.linkedin.com/in/workwithdaniel/"

def settings():
    try:
        loaded = json.loads(CONFIG.read_text(encoding="utf-8"))
        return {**DEFAULT, **loaded}
    except (OSError, ValueError):
        return json.loads(json.dumps(DEFAULT))

def save_config(cfg):
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    tmp.replace(CONFIG)

class Blob(C.Structure):
    _fields_ = [("cbData", W.DWORD), ("pbData", C.POINTER(C.c_ubyte))]

def dpapi(data, decrypt=False):
    b = C.create_string_buffer(data)
    inp = Blob(len(data), C.cast(b, C.POINTER(C.c_ubyte)))
    out = Blob()
    fn = C.windll.crypt32.CryptUnprotectData if decrypt else C.windll.crypt32.CryptProtectData
    if not fn(C.byref(inp), None, None, None, None, 1, C.byref(out)):
        raise OSError("Windows credential protection failed")
    try:
        return C.string_at(out.pbData, out.cbData)
    finally:
        C.windll.kernel32.LocalFree.argtypes = [W.HLOCAL]
        C.windll.kernel32.LocalFree.restype = W.HLOCAL
        C.windll.kernel32.LocalFree(C.cast(out.pbData, W.HLOCAL))

def session_path(account):
    aid = account["id"]
    if not re.fullmatch(r"[a-f0-9]{32}", aid):
        raise ValueError("Invalid account ID")
    return ROOT / (aid + ".session")

def save_session(account, state):
    path = session_path(account)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(dpapi(json.dumps(state).encode()))
    tmp.replace(path)

def get_session(account):
    return json.loads(dpapi(session_path(account).read_bytes(), True))

def percent(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 100:
        return round(v)
    return None

def window(data, key, reset_key):
    if not isinstance(data, dict):
        return (None, None)
    return (percent(data.get(key)), data.get(reset_key))

def parse_claude(raw):
    result = {"5h": window(raw.get("five_hour"), "utilization", "resets_at"),
              "Weekly": window(raw.get("seven_day"), "utilization", "resets_at")}
    for key, value in raw.items():
        if key not in ("five_hour", "seven_day") and isinstance(value, dict) and "utilization" in value:
            result[key.replace("_", " ")] = window(value, "utilization", "resets_at")
    for item in raw.get("limits") or []:
        if not isinstance(item, dict): continue
        scope = item.get("scope") or {}
        model = scope.get("model") or {}
        label = model.get("display_name") or item.get("kind")
        if label:
            result[str(label) + " " + str(item.get("group", ""))] = window(item, "percent", "resets_at")
    return result

def parse_codex(raw, official=False):
    if official:
        rate = raw.get("rateLimits") or {}
        groups = raw.get("rateLimitsByLimitId") or {}
        fields = ("primary", "secondary", "usedPercent", "resetsAt", "windowDurationMins")
    else:
        rate = raw.get("rate_limit") or {}
        groups = raw.get("additional_rate_limits") or {}
        fields = ("primary_window","secondary_window","used_percent","reset_at","limit_window_seconds")
    first, second, p, reset, duration = fields
    result = {"5h": (None,None), "Weekly": (None,None)}
    def add(rate, label=None):
        if not isinstance(rate,dict): return
        for key, default in [(first,"5h"),(second,"Weekly")]:
            w = rate.get(key)
            if not isinstance(w,dict): continue
            mins = w.get(duration)
            if not official and isinstance(mins,(int,float)): mins /= 60
            name = {300:"5h",10080:"Weekly"}.get(mins, default if mins is None else str(mins)+" min")
            result[(label+" "+name) if label else name] = window(w,p,reset)
    add(rate)
    if isinstance(groups,list):
        groups = {str(x.get("model") or x.get("name") or i):x for i,x in enumerate(groups) if isinstance(x,dict)}
    if isinstance(groups,dict):
        for k,v in groups.items():
            if k != "codex": add(v,str(k))
    return result

def require_usage(values):
    if not any(v[0] is not None for v in values.values()):
        raise RuntimeError("No usage percentages returned")
    return values

def get_json(request, url, headers=None):
    # Only explicit provider HTTPS endpoints; do not follow redirects.
    r = request.get(url, headers={"Accept":"application/json", **(headers or {})},
                    timeout=15000, max_redirects=0)
    if not r.ok:
        raise RuntimeError("Provider returned HTTP " + str(r.status))
    try:
        return r.json()
    except Exception:
        raise RuntimeError("Provider did not return usage JSON") from None

def usage_from_request(provider, account, request):
    base = PROVIDERS[provider]
    if provider == "Claude":
        orgs = get_json(request, base + "/api/organizations")
        if not isinstance(orgs,list):
            raise RuntimeError("Sign-in required or organization list changed")
        orgs = [o for o in orgs if isinstance(o,dict) and o.get("uuid") and "api" not in (o.get("capabilities") or [])]
        if not orgs: raise RuntimeError("No Claude subscription organization found")
        org = account.get("org")
        if not org:
            if len(orgs) > 1:
                raise OrgChoice([(str(o["uuid"]),str(o.get("name") or o["uuid"])) for o in orgs])
            org = str(orgs[0]["uuid"])
        if org not in [str(o["uuid"]) for o in orgs] or not re.fullmatch(r"[a-fA-F0-9-]{36}",org):
            raise RuntimeError("Select a valid Claude organization")
        return require_usage(parse_claude(get_json(request, base + "/api/organizations/" + org + "/usage")))
    s = get_json(request, base + "/api/auth/session")
    token = s.get("accessToken") if isinstance(s,dict) else None
    if not token: raise RuntimeError("Sign-in required")
    headers = {"Authorization":"Bearer "+token}
    account_id = s.get("account_id") or s.get("accountId") or (s.get("account") or {}).get("id")
    if account_id: headers["ChatGPT-Account-Id"] = str(account_id)
    return require_usage(parse_codex(get_json(request,base+"/backend-api/wham/usage",headers)))

class OrgChoice(Exception):
    def __init__(self, items): self.items = items

def codex_exe():
    root = pathlib.Path(os.environ["APPDATA"]) / "npm" / "node_modules" / "@openai" / "codex"
    for p in root.glob("node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe"):
        return p
    raise RuntimeError("Installed Codex CLI executable not found")

def codex_environment(account=None):
    env=os.environ.copy()
    if account and account.get("kind")=="codex_managed":
        aid=account["id"]
        if not re.fullmatch(r"[a-f0-9]{32}",aid):
            raise ValueError("Invalid account ID")
        directory=ROOT/"codex-accounts"/aid
        directory.mkdir(parents=True,exist_ok=True)
        env["CODEX_HOME"]=str(directory)
    return env

class CodexRPC:
    def __init__(self,account=None):
        self.proc=subprocess.Popen([str(codex_exe()),"app-server"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL,text=True,encoding="utf-8",errors="replace",
                                   creationflags=NO_WINDOW,cwd=str(ROOT),env=codex_environment(account))
        self.q=queue.Queue()
        def reader():
            for line in self.proc.stdout:
                try:self.q.put(json.loads(line))
                except ValueError:pass
            self.q.put(None)
        threading.Thread(target=reader,daemon=True).start()
    def send(self,obj):
        self.proc.stdin.write(json.dumps(obj)+"\n");self.proc.stdin.flush()
    def wait(self,predicate,seconds=25,cancelled=None):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            if cancelled and cancelled.is_set():return None
            try:obj=self.q.get(timeout=min(.25,max(.01,deadline-time.monotonic())))
            except queue.Empty:continue
            if obj is None:break
            if predicate(obj):return obj
        if cancelled and cancelled.is_set():return None
        raise RuntimeError("Codex did not respond in time")
    def request(self,ident,method,params=None):
        req={"id":ident,"method":method}
        if params is not None:req["params"]=params
        self.send(req)
        result=self.wait(lambda obj:obj.get("id")==ident)
        if "error" in result:raise RuntimeError("Codex rejected "+method)
        return result.get("result") or {}
    def initialize(self):
        self.request(1,"initialize",{"clientInfo":{"name":"ai_usage_tracker","title":"AI Usage Tracker","version":"1.0"}})
        self.send({"method":"initialized"})
    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait()

def cli_usage(account=None):
    rpc=CodexRPC(account)
    try:
        rpc.initialize()
        return require_usage(parse_codex(rpc.request(2,"account/rateLimits/read"),True))
    finally:rpc.close()

def begin_codex_login(rpc):
    response=rpc.request(3,"account/login/start",{"type":"chatgpt","useHostedLoginSuccessPage":True,"appBrand":"codex"})
    url=response.get("authUrl","")
    host=urlsplit(url).hostname or ""
    if urlsplit(url).scheme!="https" or not (host=="openai.com" or host.endswith(".openai.com") or host=="chatgpt.com" or host.endswith(".chatgpt.com")):
        raise RuntimeError("Unexpected Codex sign-in address")
    if not response.get("loginId"):raise RuntimeError("Codex did not start sign-in")
    return response

def codex_login(account,cancelled):
    # The official Codex process owns the browser callback and credentials.
    # The tracker neither reads nor exports its credential store.
    rpc=CodexRPC(account)
    login_id=None
    try:
        rpc.initialize()
        response=begin_codex_login(rpc);login_id=response["loginId"]
        if cancelled.is_set():return False
        if not webbrowser.open(response["authUrl"]):raise RuntimeError("Could not open your default browser")
        result=rpc.wait(lambda obj:obj.get("method")=="account/login/completed" and
                        obj.get("params",{}).get("loginId")==login_id,600,cancelled)
        if result is None:return False
        login_id=None
        return bool(result.get("params",{}).get("success"))
    finally:
        if login_id:
            try:rpc.request(4,"account/login/cancel",{"loginId":login_id})
            except Exception:pass
        rpc.close()

# ---- Claude via the browser helper extension ----
# The browser keeps the claude.ai login and won't share it with outside programs.
# The helper extension (browser-helper folder) lives inside the browser, reads the
# usage with that login, and POSTs it here. This receiver listens on this computer
# only (127.0.0.1) and accepts posts only from browser extensions.
BRIDGE_PORT=47231
BRIDGE_FILE=ROOT/"claude-bridge.json"
BRIDGE_MAX_AGE=20*60  # older than this = browser closed or helper missing
_bridge_lock=threading.Lock()

def bridge_data():
    try:return json.loads(BRIDGE_FILE.read_text(encoding="utf-8"))
    except (OSError,ValueError):return None

def start_bridge():
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def reply(self,code):
            self.send_response(code);self.send_header("Content-Length","0");self.end_headers()
        def do_POST(self):
            origin=self.headers.get("Origin","")
            if self.path!="/claude" or not origin.startswith(("chrome-extension://","extension://")):
                return self.reply(403)
            n=int(self.headers.get("Content-Length") or 0)
            if n<=0 or n>500000:return self.reply(413)
            try:body=json.loads(self.rfile.read(n))
            except ValueError:return self.reply(400)
            if not isinstance(body,dict) or not isinstance(body.get("orgs"),list):return self.reply(400)
            clean={"received":time.time(),"error":str(body.get("error") or "")[:200],
                   "orgs":[{"uuid":str(o["uuid"]),"name":str(o.get("name") or o["uuid"])[:100],
                            "usage":o.get("usage") if isinstance(o.get("usage"),dict) else {}}
                           for o in body["orgs"] if isinstance(o,dict) and o.get("uuid")]}
            with _bridge_lock:
                tmp=BRIDGE_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(clean),encoding="utf-8");tmp.replace(BRIDGE_FILE)
            self.reply(204)
    server=ThreadingHTTPServer(("127.0.0.1",BRIDGE_PORT),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server

def bridge_usage(account, snapshot=None):
    d=bridge_data() if snapshot is None else snapshot
    if not d:raise RuntimeError("No data from browser helper yet (see README: install it)")
    age=time.time()-float(d.get("received",0))
    if age>BRIDGE_MAX_AGE:
        raise RuntimeError("No update for "+str(int(age//60))+" min: is your browser open?")
    orgs=d.get("orgs") or []
    if not orgs:raise RuntimeError(d.get("error") or "Not signed in to claude.ai in your browser")
    # Hide organisations with no plan usage (e.g. an empty personal org), so
    # they never appear in the organisation choice.
    orgs=[o for o in orgs if any(v[0] is not None for v in parse_claude(o.get("usage") or {}).values())]
    if not orgs:raise RuntimeError("No Claude plan usage found for this browser login")
    org=account.get("org")
    if not org:
        if len(orgs)>1:raise OrgChoice([(o["uuid"],o["name"]) for o in orgs])
        org=orgs[0]["uuid"]
    match=[o for o in orgs if o["uuid"]==org]
    if not match:raise RuntimeError("Select a valid Claude organization")
    return require_usage(parse_claude(match[0]["usage"]))

def fetch_usage(provider, account):
    if account.get("kind") in ("cli","codex_managed"): return cli_usage(account)
    if provider=="Claude": return bridge_usage(account)
    raise RuntimeError("Unsupported account type")

def fetch_usage_sample(provider,account):
    if provider=="Claude" and account.get("kind") not in ("cli","codex_managed"):
        snapshot=bridge_data()
        if not snapshot:raise RuntimeError("No data from browser helper yet (see README: install it)")
        return bridge_usage(account,snapshot),float(snapshot["received"])
    return fetch_usage(provider,account),time.time()

def filter_state(provider,state):
    host="claude.ai" if provider=="Claude" else "chatgpt.com"
    return {"cookies":[c for c in state.get("cookies",[]) if
                       c.get("domain","").lstrip(".")==host or c.get("domain","").endswith("."+host)],
            "origins":[]}

def signin_channels():
    # A dedicated sign-in window uses an installed Chromium engine, not a
    # user's existing browser profile. Prefer the default browser if supported.
    prog=""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r"Software\\Microsoft\\Windows\\Shell\\Associations\\UrlAssociations\\https\\UserChoice") as k:
            prog=str(winreg.QueryValueEx(k,"ProgId")[0]).lower()
    except OSError:pass
    preferred="chrome" if "chrome" in prog else "msedge" if "edge" in prog else None
    return list(dict.fromkeys([c for c in (preferred,"chrome","msedge",None) if c is not None]+[None]))

def login_dedicated(provider, account, ready, cancelled, x, y):
    if provider!="Claude":raise RuntimeError("Use official Codex sign-in")
    # Temporary browser data belongs to this sign-in only. No existing
    # Edge/Chrome profile is opened, read, or modified. Retain only the
    # existing encrypted app-session format after the user completes sign-in.
    from playwright.sync_api import sync_playwright,Error
    url=PROVIDERS[provider]+"/login"
    with tempfile.TemporaryDirectory(prefix="signin-",dir=ROOT,ignore_cleanup_errors=True) as folder:
        with sync_playwright() as p:
            ctx=None
            for channel in signin_channels():
                if cancelled.is_set():return False
                try:
                    kwargs={"channel":channel} if channel else {}
                    ctx=p.chromium.launch_persistent_context(folder,headless=False,
                        args=["--app="+url,"--window-position="+str(x+50)+","+str(y+40),"--window-size=1000,860","--no-first-run"],
                        ignore_default_args=["about:blank"],no_viewport=True,timeout=15000,**kwargs)
                    break
                except Error:continue
            if ctx is None:raise RuntimeError("No usable Chrome, Edge or Playwright Chromium browser found")
            try:
                page=ctx.pages[0] if ctx.pages else ctx.new_page()
                if not page.url.startswith(PROVIDERS[provider]):page.goto(url,wait_until="domcontentloaded",timeout=60000)
                while not ready.wait(.25):
                    if cancelled.is_set():return False
                    if not ctx.pages:return False
                if cancelled.is_set():return False
                state=filter_state(provider,ctx.storage_state())
                if not any(c.get("name")=="sessionKey" and c.get("value") for c in state["cookies"]):
                    raise RuntimeError("Claude sign-in was not completed")
                save_session(account,state)
                return True
            finally:ctx.close()

def login(provider, account, ready, cancelled, x, y):
    """Default-browser sign-in test; verify usage rather than claim a successful login."""
    if provider!="Claude":raise RuntimeError("Use official Codex sign-in")
    if cancelled.is_set():return False
    # Opening claude.ai in the normal browser makes the helper extension report
    # straight away. The tracker never sees the login itself, only the usage.
    opened=time.time()
    os.startfile(PROVIDERS[provider]+"/settings/usage")
    while not ready.wait(.25):
        if cancelled.is_set():return False
    if cancelled.is_set():return False
    deadline=time.time()+20
    while time.time()<deadline:
        d=bridge_data()
        if d and float(d.get("received",0))>=opened-60:break
        if cancelled.wait(.5):return False
    try:
        bridge_usage(account)
    except OrgChoice:
        return True
    return True


def reset_text(value):
    try:
        if isinstance(value,(float,int)):
            d=dt.datetime.fromtimestamp(value).astimezone()
        elif isinstance(value,str):
            d=dt.datetime.fromisoformat(value.replace("Z","+00:00")).astimezone()
        else: return "not reported"
        return d.strftime("%a %d %b %H:%M")
    except (ValueError,OSError,OverflowError):
        return "not reported"

def left_area():
    # Find leftmost monitor without altering any existing windows.
    rects=[]
    cbtype=C.WINFUNCTYPE(W.BOOL,W.HMONITOR,W.HDC,C.POINTER(W.RECT),W.LPARAM)
    @cbtype
    def callback(m,h,r,l):
        rects.append((r.contents.left,r.contents.top,r.contents.right,r.contents.bottom))
        return True
    C.windll.user32.EnumDisplayMonitors(None,None,callback,0)
    return min(rects,key=lambda r:r[0]) if rects else (0,0,1000,800)

def place(win,x,y):
    # Tk negative geometry offsets mean "from right", not absolute monitor coordinates.
    win.update_idletasks()
    user32=C.windll.user32
    user32.GetAncestor.argtypes=[W.HWND,W.UINT]
    user32.GetAncestor.restype=W.HWND
    user32.SetWindowPos.argtypes=[W.HWND,W.HWND,C.c_int,C.c_int,C.c_int,C.c_int,W.UINT]
    user32.SetWindowPos.restype=W.BOOL
    hwnd=user32.GetAncestor(win.winfo_id(),2)
    if not user32.SetWindowPos(hwnd,None,int(x),int(y),0,0,0x0001|0x0004|0x0010):
        raise OSError("Could not position widget")

if __name__=="__main__":
    if "--test-codex" in sys.argv:
        try: print(json.dumps(cli_usage()))
        except Exception as e: print(type(e).__name__+": "+str(e));sys.exit(1)
    elif "--self-test" in sys.argv:
        assert parse_claude({"five_hour":{"utilization":23},"seven_day":{"utilization":0}})["5h"][0]==23
        assert parse_claude({})["Weekly"][0] is None
        assert parse_codex({"rateLimits":{"primary":{"usedPercent":19,"windowDurationMins":300},"secondary":{"usedPercent":44,"windowDurationMins":10080}}},True)["Weekly"][0]==44
        assert parse_codex({"rate_limit":{"primary_window":{"used_percent":27,"limit_window_seconds":18000}}})["5h"][0]==27
        assert dpapi(dpapi(b"synthetic-test"),True)==b"synthetic-test"
        print("Five tests passed")
    else:
        if show_existing():sys.exit(0)
        try:start_bridge()
        except OSError as exc:
            messagebox.showwarning("AI Usage Tracker","Could not start the Claude receiver (port "+str(BRIDGE_PORT)+" busy?): "+str(exc))
        from ui import App
        root=tk.Tk();app=App(root,"--demo" in sys.argv)
        try:
            app.tray=Tray(app)
        except Exception as exc:
            messagebox.showwarning("AI Usage Tracker","System tray unavailable: "+str(exc),parent=root)
            app.cfg["show_widget"]=True
        try:
            app.start()
            if not app.tray or "--configure" in sys.argv:app.open_settings()
            if "--measure" in sys.argv:root.after(15000,app.exit_app)
            root.mainloop()
        finally:
            if app.tray:app.tray.close()
