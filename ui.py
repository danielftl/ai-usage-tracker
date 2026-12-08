"""Independent floating display, taskbar display and on-demand control panel."""
import ctypes as C
from ctypes import wintypes as W
import datetime as dt
import json
import queue
import threading
import uuid
import tkinter as tk
from tkinter import ttk, colorchooser, simpledialog, messagebox
import webbrowser
import tracker as b
from tray import startup_enabled,set_startup
from history import History,HistoryView,draw_compact,dates_for

PERIODS=("5h","Weekly")
COLORS={"Claude":{"5h":"#F4A261","Weekly":"#F5D76E"},
        "Codex":{"5h":"#72DBA4","Weekly":"#83B8FF"}}

def monitors():
    rects=[]
    cbtype=C.WINFUNCTYPE(W.BOOL,W.HMONITOR,W.HDC,C.POINTER(W.RECT),W.LPARAM)
    @cbtype
    def cb(m,h,r,l):
        q=r.contents;rects.append((q.left,q.top,q.right,q.bottom));return True
    C.windll.user32.EnumDisplayMonitors(None,None,cb,0)
    return rects or [b.left_area()]

def visible_position(x,y,width,height):
    rs=monitors()
    # Allow dragging across monitors; clamp only when the widget leaves every screen.
    r=min(rs,key=lambda q: max(q[0]-x,0,x-q[2]+1)**2+max(q[1]-y,0,y-q[3]+1)**2)
    return max(r[0],min(r[2]-min(width,r[2]-r[0]),x)),max(r[1],min(r[3]-min(height,r[3]-r[1]),y))

def migrate(cfg):
    cfg.setdefault("show_widget",True)
    cfg.setdefault("show_taskbar",True)
    cfg.setdefault("tray_font",14)
    cfg.setdefault("measurements",{})
    for p,accounts in cfg["accounts"].items():
        for a in accounts:
            for period in PERIODS:
                key=a["id"]+":"+period
                on=a["id"]==cfg.get("selected",{}).get(p) or len(accounts)==1
                cfg["measurements"].setdefault(key,{"widget":on,"taskbar":on,"color":COLORS[p][period]})
    return cfg

class App:
    def __init__(self,root,demo=False):
        self.root=root;root.withdraw();root.title("AI Usage Tracker")
        self.demo=demo;self.cfg=migrate(b.settings())
        self.tray=None;self.widget=None;self.panel=None
        self.widget_visible=False;self.data={};self.status={};self.events=queue.Queue()
        self.busy=False;self.rerun=False;self.timer=None;self.login_active=None
        self.org_choices={};self.cells={};self.drag=None;self.login_window=None
        if demo:
            self.cfg=json.loads(json.dumps(self.cfg))
            self.cfg["accounts"]={"Claude":[{"id":"demo-claude","name":"Personal","kind":"browser"},{"id":"demo-work","name":"Business","kind":"browser"}],"Codex":[{"id":"local-codex","name":"Existing Codex login","kind":"cli"}]}
            self.cfg["measurements"]={}
            self.cfg["selected"]={"Claude":"demo-claude","Codex":"local-codex"}
            migrate(self.cfg)
            for key,values in {"demo-claude":(35,68),"demo-work":(20,55),"local-codex":(12,42)}.items():
                self.data[key]={period:(n,None) for period,n in zip(PERIODS,values)}
                self.status[key]="Demo"
        self.history=None if demo else History(b.ROOT/'usage-history.sqlite3')
        self.history_view=None
        self.history_error=None
        self.widget_days=0;self.widget_charts={}
        self.root.after(100,self.poll)

    def start(self):
        self.paint(rebuild=True)
        if not self.demo:self.root.after(300,self.refresh)
        if not self.widget_visible and not self.cfg["show_taskbar"]:self.open_settings()

    def persist(self):
        if not self.demo:b.save_config(self.cfg)

    def accounts(self):
        for p,accounts in self.cfg["accounts"].items():
            for a in accounts:yield p,a

    def rows(self,display=None):
        for p,a in self.accounts():
            for period in PERIODS:
                key=a["id"]+":"+period
                pref=self.cfg["measurements"][key]
                if display and not pref[display]:continue
                yield p,a,period,key,pref

    def author_link(self,parent,bg=None,fg=None):
        kw={"text":"By Daniel Tan","font":("Segoe UI",9,"underline"),"cursor":"hand2"}
        if bg:kw["bg"]=bg
        if fg:kw["fg"]=fg
        label=tk.Label(parent,**kw)
        label.bind("<Button-1>",lambda e:webbrowser.open(b.AUTHOR_URL))
        return label

    def value(self,a,period):
        n,reset=self.data.get(a["id"],{}).get(period,(None,None))
        status=self.status.get(a["id"],"Not signed in" if a.get("kind")!="cli" else "Not refreshed")
        stale=status.startswith(("Error","Sign in","Select"))
        return n,reset,status,stale

    def caption(self,p,a,period):
        # Short labels when there is only one account for a provider.
        return p+(" "+a["name"] if len(self.cfg["accounts"][p])>1 else "")+" "+period

    def widget_range(self,days):
        self.widget_days=days
        self.paint(rebuild=True)

    def paint_widget_history(self):
        if not self.widget_days:return
        cache={}
        for p,a,period,key,pref in self.rows("widget"):
            canvas=self.widget_charts.get(key)
            if canvas is None:continue
            aid=a["id"]
            if aid not in cache:
                try:cache[aid]=self.history.read(aid,self.widget_days) if self.history else (dates_for(self.widget_days),[])
                except Exception:cache[aid]=(dates_for(self.widget_days),[])
            dates,rows=cache[aid]
            draw_compact(canvas,self.widget_days,period,dates,rows,pref["color"],self.cfg["fg"],max(20,self.cfg["minutes"]*2+2)*60)

    def tray_tip(self,p,a,period,n,reset,status,stale,peaks):
        # Keep the prefix used by the native label icon, with room for all three peaks.
        prefix=f"{p} / {a['name'][:24]} / {period}: "
        current="Unavailable" if n is None else str(n)+"% used"
        if stale:current+=" (stale)"
        history=" | Peak today/7d/30d: "+"/".join("-" if v is None else str(v)+"%" for v in peaks)
        tip=prefix+current+history
        if reset:tip+=" | Reset "+b.reset_text(reset)
        elif n is None:tip+=" | "+status
        return tip[:127]

    def paint(self,rebuild=False):
        if self.cfg["show_widget"]:
            if not self.widget or rebuild:self.build_widget()
            for p,a,period,key,pref in self.rows("widget"):
                if key not in self.cells:continue
                n,_,_,stale=self.value(a,period)
                self.cells[key].configure(text=("-" if n is None else str(n)+"%")+("*" if stale and n is not None else ""))
            self.paint_widget_history()
        elif self.widget:self.destroy_widget()
        specs=[];peak_cache={}
        if self.cfg["show_taskbar"]:
            for p,a,period,key,pref in self.rows("taskbar"):
                n,reset,status,stale=self.value(a,period)
                aid=a["id"]
                if aid not in peak_cache:
                    try:peak_cache[aid]=self.history.peaks(aid) if self.history else {}
                    except Exception:peak_cache[aid]={}
                tip=self.tray_tip(p,a,period,n,reset,status,stale,peak_cache[aid].get(period,(None,None,None)))
                specs.append((key,"-" if n is None else str(n),pref["color"],self.cfg["bg"],self.cfg["tray_font"],tip))
        if self.tray:self.tray.update_icons(specs)
        if self.panel:
            self.update_status()
            self.update_details()

    def destroy_widget(self):
        if self.widget:
            self.cfg["position"]=[self.widget.winfo_x(),self.widget.winfo_y()]
            self.widget.destroy();self.widget=None;self.cells={};self.widget_charts={}
        self.widget_visible=False

    def hide_widget(self):
        self.cfg["show_widget"]=False;self.destroy_widget();self.persist();self.sync_controls();self.paint()

    def show_widget(self):
        self.cfg["show_widget"]=True;self.persist();self.sync_controls();self.paint()

    def toggle_widget(self):
        if self.widget_visible:self.hide_widget()
        else:self.show_widget()

    def build_widget(self):
        self.destroy_widget()
        w=tk.Toplevel(self.root);self.widget=w;w.title("AI Usage Tracker")
        w.overrideredirect(True);w.attributes("-topmost",self.cfg["top"])
        bg=self.cfg["bg"];fg=self.cfg["fg"];size=self.cfg["font"]
        w.configure(bg=bg)
        bar=tk.Frame(w,bg=bg,bd=1,relief="solid");bar.pack(fill="both",expand=True)
        targets=[bar]
        self.cells={};self.widget_charts={}
        for p,a,period,key,pref in self.rows("widget"):
            f=tk.Frame(bar,bg=bg,padx=10,pady=5);f.pack(side="left")
            t=tk.Label(f,text=self.caption(p,a,period),bg=bg,fg=pref["color"],font=("Segoe UI",max(8,size-7)));t.pack()
            v=tk.Label(f,text="-",bg=bg,fg=pref["color"],font=("Segoe UI",size,"bold"));v.pack()
            self.cells[key]=v;targets.extend([f,t,v])
            if self.widget_days:
                c=tk.Canvas(f,width=max(105,size*6),height=54,bg=bg,highlightthickness=0)
                c.pack(pady=(2,0));self.widget_charts[key]=c;targets.append(c)
        if not self.cells:
            t=tk.Label(bar,text="No measurements selected",fg=fg,bg=bg,padx=12,pady=8);t.pack(side="left");targets.append(t)
        controls=tk.Frame(bar,bg=bg);controls.pack(side="left",fill="y",padx=4)
        for text,cmd in [("Settings",self.open_settings),("X",self.hide_widget)]:
            tk.Button(controls,text=text,command=cmd,bd=0,bg=bg,fg=fg,activebackground=bg,activeforeground=fg,cursor="hand2").pack(fill="x")
        ranges=tk.Frame(w,bg=bg);ranges.pack()
        for days,label in ((0,"Current"),(1,"Today"),(7,"7 days"),(30,"30 days")):
            tk.Button(ranges,text=label,command=lambda d=days:self.widget_range(d),
                bd=0,bg=bg,fg=fg,activebackground=bg,activeforeground=fg,
                relief="flat",font=("Segoe UI",9,"bold" if self.widget_days==days else "normal"),
                cursor="hand2",padx=5,pady=1).pack(side="left")
        if self.widget_days>1:
            tk.Label(w,text="Daily peak quota used",fg=fg,bg=bg,font=("Segoe UI",8)).pack()
        elif self.widget_days==1:
            tk.Label(w,text="Quota used today",fg=fg,bg=bg,font=("Segoe UI",8)).pack()
        self.author_link(w,bg,fg).pack(pady=(0,3))
        for target in targets:
            target.bind("<ButtonPress-1>",self.down)
            target.bind("<B1-Motion>",self.move)
            target.bind("<ButtonRelease-1>",self.up)
        w.protocol("WM_DELETE_WINDOW",self.hide_widget)
        w.update_idletasks()
        l,t,r,_=b.left_area()
        x,y=self.cfg.get("position") or [r-w.winfo_reqwidth()-20,t+45]
        b.place(w,*visible_position(x,y,w.winfo_reqwidth(),w.winfo_reqheight()))
        self.widget_visible=True

    def down(self,e):
        self.drag=(e.x_root-self.widget.winfo_x(),e.y_root-self.widget.winfo_y())
    def move(self,e):
        if self.drag and self.widget:
            # No monitor restriction; position follows the mouse.
            b.place(self.widget,e.x_root-self.drag[0],e.y_root-self.drag[1])
    def up(self,e):
        self.drag=None
        if self.widget:
            w=self.widget
            pos=visible_position(w.winfo_x(),w.winfo_y(),w.winfo_width(),w.winfo_height())
            b.place(w,*pos);self.cfg["position"]=list(pos);self.persist()

    def refresh_targets(self):
        ids=set()
        for display,flag in (("widget","show_widget"),("taskbar","show_taskbar")):
            if self.cfg[flag]:
                ids.update(a["id"] for _,a,_,_,_ in self.rows(display))
        if self.panel:ids.update(a["id"] for _,a in self.accounts())
        return [(p,dict(a)) for p,a in self.accounts() if a["id"] in ids]

    def refresh(self):
        if self.demo:return
        if self.busy:self.rerun=True;return
        if self.timer:self.root.after_cancel(self.timer);self.timer=None
        targets=self.refresh_targets()
        self.busy=True
        def run():
            for p,a in targets:
                aid=a["id"]
                try:
                    values,observed=b.fetch_usage_sample(p,a)
                    if self.history:
                        try:self.history.record(aid,values,observed)
                        except Exception as exc:
                            self.events.put(("history_error",aid,type(exc).__name__))
                    self.events.put(("usage",aid,values))
                except b.OrgChoice as exc:self.events.put(("org",aid,exc.items))
                except FileNotFoundError:self.events.put(("error",aid,"Sign in required"))
                except RuntimeError as exc:self.events.put(("error",aid,"Error: "+str(exc)[:100]))
                except Exception as exc:self.events.put(("error",aid,"Error: "+type(exc).__name__))
            self.events.put(("finished",))
        threading.Thread(target=run,daemon=True).start()

    def reschedule(self):
        if self.timer:self.root.after_cancel(self.timer)
        self.timer=self.root.after(self.cfg["minutes"]*60000,self.refresh)

    def poll(self):
        if self.tray:
            self.tray.drain()
            if self.tray.closed:return
        changed=False
        try:
            while True:
                e=self.events.get_nowait();kind=e[0]
                if kind=="finished":
                    self.busy=False
                    if self.rerun:self.rerun=False;self.refresh()
                    else:self.reschedule()
                elif kind=="login":
                    self.busy=False;self.login_active=None
                    aid,ok,*errors=e[1:]
                    if self.login_window and self.login_window.winfo_exists():self.login_window.destroy()
                    self.login_window=None
                    self.status[aid]="Checking sign-in" if ok else (errors[0] if errors else "Sign in required")
                    if ok:self.refresh()
                    else:self.reschedule()
                else:
                    aid,value=e[1:]
                    if kind=="usage":
                        self.data[aid]=value;self.status[aid]="Updated "+dt.datetime.now().strftime("%H:%M")
                        self.org_choices.pop(aid,None)
                    elif kind=="history_error":self.history_error=value
                    elif kind=="error":self.status[aid]=value
                    elif kind=="org":
                        self.org_choices[aid]=value;self.status[aid]="Select organization"
                    changed=True
        except queue.Empty:pass
        if changed:self.paint()
        elif self.panel:self.update_status()
        self.root.after(150,self.poll)

    def apply_selection(self,key,display,var):
        self.cfg["measurements"][key][display]=var.get()
        self.persist();self.paint(rebuild=True);self.refresh()

    def choose_color(self,key,button):
        pref=self.cfg["measurements"][key]
        v=colorchooser.askcolor(pref["color"],parent=self.panel)[1]
        if v:
            pref["color"]=v;button.configure(bg=v)
            self.persist();self.paint(rebuild=True)

    def add(self,p):
        if self.busy:
            messagebox.showinfo("AI Usage Tracker","Refresh in progress. Try again shortly.",parent=self.panel);return
        if self.demo:return
        name=simpledialog.askstring("Add "+p+" account","Account name (e.g. Personal or Business):",parent=self.panel)
        if not name or not name.strip():return
        name=name.strip()
        if any(a["name"]==name for a in self.cfg["accounts"][p]):
            messagebox.showinfo("AI Usage Tracker","That account name already exists.",parent=self.panel);return
        a={"id":uuid.uuid4().hex,"name":name,"kind":"codex_managed" if p=="Codex" else "browser"}
        self.cfg["accounts"][p].append(a)
        for period in PERIODS:self.cfg["measurements"][a["id"]+":"+period]={"widget":True,"taskbar":True,"color":COLORS[p][period]}
        self.persist();self.rebuild_panel();self.paint(rebuild=True);self.start_login(p,a)

    def organization(self,p,a):
        choices=self.org_choices.get(a["id"])
        if not choices:return
        options="\n".join(f"{i+1}. {name}" for i,(_,name) in enumerate(choices))
        n=simpledialog.askinteger("Claude organization","Choose organization:\n"+options,minvalue=1,maxvalue=len(choices),parent=self.panel)
        if n:
            a["org"]=choices[n-1][0];self.org_choices.pop(a["id"],None)
            self.persist();self.refresh()

    def start_login(self,p,a):
        if self.demo:return
        if self.busy:
            messagebox.showinfo("AI Usage Tracker","Refresh in progress. Try again shortly.",parent=self.panel);return
        if a["id"] in self.org_choices:self.organization(p,a);return
        if p=="Codex" and a.get("kind")!="cli":
            a["kind"]="codex_managed";self.persist()
        self.busy=True;self.status[a["id"]]="Signing in";self.update_status()
        ready=threading.Event();cancel=threading.Event();self.login_active=(ready,cancel)
        l,t,_,_=b.left_area()
        box=tk.Toplevel(self.root);box.title("Sign in to "+p);box.geometry("410x190");b.place(box,l+60,t+70)
        self.login_window=box
        managed=p=="Codex" and a.get("kind")=="codex_managed"
        instructions=("Complete Codex sign-in in your normal browser.\nThis window closes automatically when sign-in succeeds." if managed else "Claude just opened in your normal browser.\nIf you're not signed in there, sign in.\nThen click Done. (Needs the browser helper - see README.)")
        ttk.Label(box,text=instructions,justify="center",padding=15).pack()
        self.author_link(box).pack(side="bottom",pady=5)
        def finish(ok):
            if not ok:cancel.set()
            ready.set()
            if box.winfo_exists():box.destroy()
        row=ttk.Frame(box);row.pack()
        if not managed:ttk.Button(row,text="Done",command=lambda:finish(True)).pack(side="left",padx=6)
        ttk.Button(row,text="Cancel",command=lambda:finish(False)).pack(side="left",padx=6)
        box.protocol("WM_DELETE_WINDOW",lambda:finish(False))
        def run():
            try:
                ok=b.codex_login(dict(a),cancel) if managed else b.login(p,dict(a),ready,cancel,l,t)
                self.events.put(("login",a["id"],ok))
            except RuntimeError as exc:
                self.events.put(("login",a["id"],False,"Error: "+str(exc)[:100]))
            except Exception:
                self.events.put(("login",a["id"],False,"Sign in required"))
        threading.Thread(target=run,daemon=True).start()

    def close_panel(self):
        if self.panel:self.panel.destroy();self.panel=None;self.history_view=None

    def open_settings(self):
        if self.panel:
            self.panel.deiconify();self.panel.lift();return
        w=tk.Toplevel(self.root);self.panel=w;w.title("AI Usage Tracker - Control panel")
        l,t,r,bt=b.left_area();w.geometry(f"{min(760,r-l-60)}x{min(700,bt-t-100)}")
        w.minsize(580,460);b.place(w,l+35,t+55)
        w.protocol("WM_DELETE_WINDOW",self.close_panel)
        self.rebuild_panel()

    def sync_controls(self):
        if self.panel:
            self.show_widget_var.set(self.cfg["show_widget"])
            self.show_taskbar_var.set(self.cfg["show_taskbar"])

    def toggle_display(self,flag,var):
        self.cfg[flag]=var.get()
        self.persist();self.paint(rebuild=flag=="show_widget");self.refresh()

    def rebuild_panel(self):
        if not self.panel:return
        w=self.panel
        for child in w.winfo_children():child.destroy()
        main=ttk.Frame(w,padding=14);main.pack(fill="both",expand=True)
        ttk.Label(main,text="AI Usage Tracker",font=("Segoe UI",16,"bold")).pack(anchor="w",pady=(0,8))
        tabs=ttk.Notebook(main);tabs.pack(fill="both",expand=True)
        acc=ttk.Frame(tabs,padding=12);display=ttk.Frame(tabs,padding=12);details=ttk.Frame(tabs,padding=12)
        tabs.add(acc,text="Accounts");tabs.add(display,text="Displays & appearance");tabs.add(details,text="Usage details")
        # Scrollable account and measurement sections accommodate multiple accounts.
        def scroll(parent):
            outer=ttk.Frame(parent);outer.pack(fill="both",expand=True)
            canvas=tk.Canvas(outer,highlightthickness=0,bg=ttk.Style().lookup("TFrame","background"))
            sc=ttk.Scrollbar(outer,orient="vertical",command=canvas.yview)
            canvas.configure(yscrollcommand=sc.set);sc.pack(side="right",fill="y");canvas.pack(side="left",fill="both",expand=True)
            inner=ttk.Frame(canvas);item=canvas.create_window(0,0,window=inner,anchor="nw")
            inner.bind("<Configure>",lambda e:canvas.configure(scrollregion=canvas.bbox("all")))
            canvas.bind("<Configure>",lambda e:canvas.itemconfigure(item,width=e.width))
            return inner
        body=scroll(acc);self.account_status={};self.account_buttons={}
        for p,accounts in self.cfg["accounts"].items():
            group=ttk.LabelFrame(body,text=p,padding=10);group.pack(fill="x",pady=(0,12))
            if not accounts:ttk.Label(group,text="Not signed in").pack(anchor="w",pady=4)
            for a in accounts:
                aid=a["id"]
                line=ttk.Frame(group);line.pack(fill="x",pady=4)
                ttk.Label(line,text=a["name"],font=("Segoe UI",10,"bold")).pack(anchor="w")
                actions=ttk.Frame(line);actions.pack(fill="x")
                status=ttk.Label(actions,text="");status.pack(side="left");self.account_status[aid]=status
                if a.get("kind")!="cli":
                    btn=ttk.Button(actions,text="Sign in",command=lambda p=p,a=a:self.start_login(p,a));btn.pack(side="right")
                    self.account_buttons[aid]=btn
                else:ttk.Label(actions,text="Uses your existing Codex login").pack(side="right")
            ttk.Button(group,text=("+ Add account" if accounts else "Sign in"),command=lambda p=p:self.add(p)).pack(anchor="w",pady=(8,0))
        self.show_widget_var=tk.BooleanVar(value=self.cfg["show_widget"])
        self.show_taskbar_var=tk.BooleanVar(value=self.cfg["show_taskbar"])
        switch=ttk.LabelFrame(display,text="Displays",padding=8);switch.pack(fill="x")
        ttk.Checkbutton(switch,text="Floating widget",variable=self.show_widget_var,command=lambda:self.toggle_display("show_widget",self.show_widget_var)).grid(row=0,column=0,sticky="w",padx=(0,16))
        ttk.Checkbutton(switch,text="Taskbar usage (near clock)",variable=self.show_taskbar_var,command=lambda:self.toggle_display("show_taskbar",self.show_taskbar_var)).grid(row=0,column=1,sticky="w")
        appearance=ttk.LabelFrame(display,text="Appearance",padding=8);appearance.pack(fill="x",pady=8)
        size=tk.IntVar(value=self.cfg["font"]);tray_size=tk.IntVar(value=self.cfg["tray_font"]);mins=tk.IntVar(value=self.cfg["minutes"])
        top=tk.BooleanVar(value=self.cfg["top"]);start=tk.BooleanVar(value=startup_enabled())
        for i,(label,var,lo,hi) in enumerate([("Widget font size",size,9,40),("Taskbar font size",tray_size,6,14),("Refresh (minutes)",mins,1,120)]):
            ttk.Label(appearance,text=label).grid(row=i,column=0,sticky="w",pady=2)
            ttk.Spinbox(appearance,textvariable=var,from_=lo,to=hi,width=7).grid(row=i,column=1,sticky="w",padx=8)
        ttk.Checkbutton(appearance,text="Always on top",variable=top).grid(row=0,column=2,sticky="w")
        ttk.Checkbutton(appearance,text="Start with Windows",variable=start).grid(row=1,column=2,sticky="w")
        def bg():
            color=colorchooser.askcolor(self.cfg["bg"],parent=w)[1]
            if color:
                self.cfg["bg"]=color;self.persist();self.paint(rebuild=True)
        ttk.Button(appearance,text="Background colour",command=bg).grid(row=2,column=2,sticky="w")
        def apply():
            try:
                f,t,m=size.get(),tray_size.get(),mins.get()
                if not (9<=f<=40 and 6<=t<=14 and 1<=m<=120):raise ValueError()
            except (ValueError,tk.TclError):
                messagebox.showerror("AI Usage Tracker","Enter widget font 9-40, taskbar font 6-14 and refresh 1-120 minutes.",parent=w);return
            if not self.demo and start.get()!=startup_enabled():
                try:set_startup(start.get(),b.__file__)
                except OSError as exc:messagebox.showerror("AI Usage Tracker",str(exc),parent=w);return
            self.cfg.update(font=f,tray_font=t,minutes=m,top=top.get());self.persist();self.paint(rebuild=True)
            if not self.busy and not self.demo:self.reschedule()
        ttk.Button(appearance,text="Apply",command=apply).grid(row=3,column=2,sticky="e",pady=4)
        table=ttk.LabelFrame(display,text="Choose measurements",padding=8);table.pack(fill="both",expand=True)
        grid=scroll(table);grid.columnconfigure(0,weight=1);self.measure_vars={}
        for i,label in enumerate(("Account / measurement","Widget","Taskbar","Colour")):
            ttk.Label(grid,text=label,font=("Segoe UI",9,"bold")).grid(row=0,column=i,sticky="w",padx=5,pady=5)
        for row,(p,a,period,key,pref) in enumerate(self.rows(),1):
            ttk.Label(grid,text=f"{p} / {a['name']} / {period}",wraplength=280).grid(row=row,column=0,sticky="w",padx=5,pady=5)
            for i,d in enumerate(("widget","taskbar"),1):
                v=tk.BooleanVar(value=pref[d]);self.measure_vars[(key,d)]=v
                ttk.Checkbutton(grid,variable=v,command=lambda k=key,d=d,v=v:self.apply_selection(k,d,v)).grid(row=row,column=i)
            btn=tk.Button(grid,text="Change",bg=pref["color"],activebackground=pref["color"],width=7)
            btn.configure(command=lambda k=key,btn=btn:self.choose_color(k,btn));btn.grid(row=row,column=3,padx=5)
        self.history_view=HistoryView(details,self)
        footer=ttk.Frame(main);footer.pack(fill="x",pady=(8,0))
        ttk.Button(footer,text="Refresh now",command=self.refresh).pack(side="left")
        ttk.Button(footer,text="Exit app",command=self.exit_app).pack(side="right")
        ttk.Button(footer,text="Close",command=self.close_panel).pack(side="right",padx=8)
        self.author_link(footer).pack(side="left",padx=12)
        self.update_status();self.update_details()

    def update_status(self):
        if not self.panel:return
        for p,a in self.accounts():
            aid=a["id"]
            if aid not in self.account_status:continue
            default="Not refreshed" if a.get("kind")=="cli" else "Not signed in"
            self.account_status[aid].configure(text=self.status.get(aid,default))
            if aid in self.account_buttons:
                btn=self.account_buttons[aid]
                btn.configure(text="Choose organization" if aid in self.org_choices else ("Sign in again" if aid in self.data else "Sign in"))

    def update_details(self):
        if self.panel and self.history_view:self.history_view.refresh()

    def exit_app(self):
        if self.login_active:
            ready,cancel=self.login_active;cancel.set();ready.set()
            messagebox.showinfo("AI Usage Tracker","Closing sign-in. Exit again when it finishes.",parent=self.panel or self.widget or self.root);return
        if self.busy:
            # Let the provider worker finish before exiting (prevents orphan CLI process).
            self.root.after(500,self.exit_app);return
        self.destroy_widget();self.persist()
        if self.tray:self.tray.close()
        self.root.destroy()
