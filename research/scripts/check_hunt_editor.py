import sys,json,queue,tkinter as tk
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from trickster_helper.ui.hunt_editor import show_hunt_editor
from tkinter import ttk

data=json.loads(Path(__file__).with_name('nontarget-skill-inspect.json').read_text(encoding='utf-8'))
engine=SimpleNamespace(hunter=SimpleNamespace(skill_catalog=data['catalog'],slots=data['slots']),commands=queue.Queue(),running=False,notify=print)
root=tk.Tk();root.withdraw();show_hunt_editor(root,engine)
win=engine.hunt_editor;win.withdraw();win.update_idletasks()
frame=win.winfo_children()[0]
rows=[]
for child in frame.winfo_children():
    if isinstance(child,ttk.Frame):rows.append(dict(width=child.winfo_width(),required=child.winfo_reqwidth()))
tree=next(child for child in frame.winfo_children() if isinstance(child,ttk.Treeview))
tree.selection_set('2109');tree.event_generate('<<TreeviewSelect>>');win.update()
result=dict(error=engine.hunt_editor_error,rows=rows,required_height=frame.winfo_reqheight(),skill_rows=len(tree.get_children()),earthquake=tree.item('2109')['values'],wind=tree.item('2111')['values'],heal=tree.item('2005')['values'])
print(json.dumps(result,ensure_ascii=False,indent=2));root.destroy()
assert not result['error']
assert all(r['required']<=980-28 for r in rows),rows
assert result['required_height']<=790
assert result['earthquake'][5]=='지면 지정' and result['wind'][5]=='키만 누르기'
assert result['heal'][6]=='OFF'
