"""Private, bounded quota history; native Tk chart views."""
import datetime as dt
import sqlite3
import time
from contextlib import closing
import tkinter as tk
from tkinter import ttk

PERIODS=("5h","Weekly")
COLORS=("#b85b16","#2161aa")
def midnight(day):
    return dt.datetime.combine(day,dt.time.min).timestamp()
def dates_for(days,now=None):
    end=dt.datetime.fromtimestamp(time.time() if now is None else now).date()
    return [end-dt.timedelta(days=days-1-i) for i in range(days)]

class History:
    def __init__(self,path):self.path=path
    def connect(self):
        db=sqlite3.connect(str(self.path),timeout=5)
        db.execute("CREATE TABLE IF NOT EXISTS readings(account TEXT,period TEXT,at INTEGER,value INTEGER NOT NULL,reset TEXT,PRIMARY KEY(account,period,at)) WITHOUT ROWID")
        return db
    def record(self,account,values,at=None):
        now=time.time();at=int(now if at is None else at)
        cutoff=int(midnight(dates_for(30,now)[0]))
        if not cutoff<=at<=now+60:return
        rows=[(account,p,at,int(v),None if r is None else str(r)) for p,(v,r) in values.items() if p in PERIODS and v is not None and 0<=v<=100]
        with closing(self.connect()) as db,db:
            db.executemany("INSERT OR IGNORE INTO readings VALUES(?,?,?,?,?)",rows)
            db.execute("DELETE FROM readings WHERE at<?",(cutoff,))
    def read(self,account,days,now=None):
        dates=dates_for(days,now)
        bounds=(account,int(midnight(dates[0])),int(midnight(dates[-1]+dt.timedelta(days=1))))
        with closing(self.connect()) as db:
            if days==1:
                rows=db.execute("SELECT period,at,value,reset FROM readings WHERE account=? AND at>=? AND at<? ORDER BY period,at",bounds).fetchall()
            else:
                rows=db.execute("SELECT period,date(at,'unixepoch','localtime'),max(value) FROM readings WHERE account=? AND at>=? AND at<? GROUP BY period,date(at,'unixepoch','localtime')",bounds).fetchall()
        return dates,rows

    def peaks(self,account,now=None):
        dates=dates_for(30,now)
        today,week,month=(int(midnight(dates[i])) for i in (-1,-7,0))
        end=int(midnight(dates[-1]+dt.timedelta(days=1)))
        with closing(self.connect()) as db:
            rows=db.execute("""SELECT period,
                max(CASE WHEN at>=? THEN value END),
                max(CASE WHEN at>=? THEN value END),max(value)
                FROM readings WHERE account=? AND at>=? AND at<? GROUP BY period""",
                (today,week,account,month,end)).fetchall()
        return {p:(a,b,c) for p,a,b,c in rows}

def draw_compact(canvas,days,period,dates,rows,color,fg,gap):
    """A small chart for one selected measurement; gaps are not zero."""
    canvas.delete("all")
    w=int(canvas.cget("width"));h=int(canvas.cget("height"))
    l,r,t,b=5,w-5,5,h-15
    def y(v):return b-(b-t)*v/100
    canvas.create_line(l,t,r,t,fill=fg,stipple="gray25")
    canvas.create_line(l,b,r,b,fill=fg,stipple="gray25")
    if days==1:
        start=midnight(dates[0]);end=midnight(dates[0]+dt.timedelta(days=1))
        def x(at):return l+(r-l)*(at-start)/(end-start)
        prev=None
        for p,at,v,reset in rows:
            if p!=period:continue
            xx,yy=x(at),y(v)
            if prev:
                pa,pv,pr=prev
                if at-pa<=gap and reset==pr and v>=pv:
                    canvas.create_line(x(pa),y(pv),xx,yy,fill=color,width=2)
            canvas.create_oval(xx-1,yy-1,xx+1,yy+1,fill=color,outline="")
            prev=(at,v,reset)
        labels=("00:00","24:00")
    else:
        peaks={date:v for p,date,v in rows if p==period}
        step=(r-l)/days
        for i,date in enumerate(dates):
            v=peaks.get(date.isoformat())
            if v is None:continue
            xx=l+i*step
            canvas.create_rectangle(xx,y(v),xx+max(1,step-1),max(b,y(v)+1),fill=color,outline="")
        labels=(dates[0].strftime("%d/%m"),dates[-1].strftime("%d/%m"))
    if not any(row[0]==period for row in rows):
        canvas.create_text(w/2,(t+b)/2,text="No data",fill=fg,font=("Segoe UI",8))
    canvas.create_text(l,h-6,text=labels[0],anchor="w",fill=fg,font=("Segoe UI",8))
    canvas.create_text(r,h-6,text=labels[1],anchor="e",fill=fg,font=("Segoe UI",8))

class HistoryView:
    def __init__(self,parent,app):
        self.app=app;self.accounts=list(app.accounts());self.cache={};self.plots={}
        row=ttk.Frame(parent);row.pack(fill="x",pady=(0,6))
        ttk.Label(row,text="Account").pack(side="left")
        self.picker=ttk.Combobox(row,state="readonly",values=[p+" / "+a["name"] for p,a in self.accounts])
        self.picker.pack(side="left",fill="x",expand=True,padx=(8,0))
        if self.accounts:self.picker.current(0)
        self.picker.bind("<<ComboboxSelected>>",lambda e:self.change_account())
        self.current=ttk.Label(parent,justify="left",wraplength=600)
        self.current.pack(fill="x",pady=(0,8))
        self.tabs=ttk.Notebook(parent);self.tabs.pack(fill="both",expand=True)
        for days,title in ((1,"Today"),(7,"7 days"),(30,"30 days")):
            frame=ttk.Frame(self.tabs,padding=6);self.tabs.add(frame,text=title)
            ttk.Label(frame,text="Quota used throughout the day (%)" if days==1 else "Highest observed quota used each day (%)").pack(anchor="w")
            legend=ttk.Frame(frame);legend.pack(fill="x",pady=3)
            for label,color in zip(("5-hour","Weekly"),COLORS):
                tk.Label(legend,text=label,fg=color,font=("Segoe UI",10,"bold")).pack(side="left",padx=(0,16))
            canvas=tk.Canvas(frame,bg="white",highlightthickness=1,highlightbackground="#d9dde3",height=205)
            canvas.pack(fill="both",expand=True)
            note=ttk.Label(frame,text="",wraplength=550);note.pack(anchor="w",pady=(5,0))
            self.plots[days]=(canvas,note)
            canvas.bind("<Configure>",lambda e,d=days:self.draw(d))
        self.tabs.bind("<<NotebookTabChanged>>",lambda e:self.refresh())
        self.refresh()
    def change_account(self):
        self.cache.clear();self.refresh()
    def refresh(self):
        i=self.picker.current()
        if not 0<=i<len(self.accounts):
            self.current.configure(text="No accounts configured")
            return
        p,a=self.accounts[i];aid=a["id"]
        from tracker import reset_text
        lines=[self.app.status.get(aid,"Not refreshed")]
        for period,(v,r) in self.app.data.get(aid,{}).items():
            lines.append(f"{period}: {'Unavailable' if v is None else str(v)+'%'} | Reset: {reset_text(r)}")
        if self.app.history_error:lines.append("History could not be saved.")
        self.current.configure(text="\n".join(lines))
        days=(1,7,30)[max(0,self.tabs.index(self.tabs.select()))]
        try:
            self.cache[days]=self.app.history.read(aid,days) if self.app.history else (dates_for(days),[])
            self.draw(days)
        except (OSError,sqlite3.Error):
            self.cache.pop(days,None);self.plots[days][0].delete("all");self.plots[days][1].configure(text="History could not be read.")
    def draw(self,days):
        if days not in self.plots:return
        c,note=self.plots[days];c.delete("all")
        if days not in self.cache:return
        dates,rows=self.cache[days];w,h=c.winfo_width(),c.winfo_height()
        if w<100 or h<100:return
        l,r,t,b=43,w-22,17,h-35
        def y(v):return b-(b-t)*v/100
        for v in (0,25,50,75,100):
            c.create_line(l,y(v),r,y(v),fill="#e5e7eb")
            c.create_text(l-6,y(v),text=str(v)+"%",anchor="e",fill="#59616c",font=("Segoe UI",8))
        if days==1:
            start=midnight(dates[0]);end=midnight(dates[0]+dt.timedelta(days=1))
            def x(stamp):return l+(r-l)*(stamp-start)/(end-start)
            for hr in (0,6,12,18,24):
                c.create_text(l+(r-l)*hr/24,b+12,text=f"{hr:02}:00",fill="#59616c",font=("Segoe UI",8))
            gap=max(20,self.app.cfg.get("minutes",5)*2+2)*60
            for period,color in zip(PERIODS,COLORS):
                prev=None
                for p,at,v,reset in rows:
                    if p!=period:continue
                    xx,yy=x(at),y(v)
                    if prev:
                        pa,pv,pr=prev
                        if at-pa<=gap and reset==pr and v>=pv:c.create_line(x(pa),y(pv),xx,yy,fill=color,width=2)
                    c.create_oval(xx-2,yy-2,xx+2,yy+2,fill=color,outline="")
                    prev=(at,v,reset)
            note.configure(text="Gaps and quota resets break the line." if rows else "No readings recorded today yet.")
        else:
            peaks={(p,date):v for p,date,v in rows};step=(r-l)/days;bw=max(2,min(12,step*.35))
            for i,date in enumerate(dates):
                xx=l+step*(i+.5)
                for k,(period,color) in enumerate(zip(PERIODS,COLORS)):
                    v=peaks.get((period,date.isoformat()))
                    if v is None:continue
                    left=xx+(k-1)*bw
                    c.create_rectangle(left,y(v),left+bw-1,max(y(v)+2,b),fill=color,outline="")
                    if days==7:c.create_text(left+bw/2,y(v)-7,text=str(v),fill=color,font=("Segoe UI",8))
                if days==7 or i in (0,days-1) or i%5==0:
                    c.create_text(xx,b+12,text=date.strftime("%d %b"),fill="#59616c",font=("Segoe UI",8))
            note.configure(text="Blank days = no recorded data. Peaks are not daily consumption." if rows else "No readings recorded for this period yet.")
        if not rows:c.create_text((l+r)/2,(t+b)/2,text="History starts when the tracker records usage.",fill="#59616c",font=("Segoe UI",10))
