"""Memory-guided map sweep. ReadProcessMemory + ordinary mouse input only.
Ctrl+Alt+F8: start/pause. Ctrl+Alt+F9: three-drill trial. F10: stop and release mouse.
Requires the analyzed Trickster client and administrator rights.
"""
import ctypes as c
from ctypes import wintypes as w
from collections import deque
import heapq,json,math,os,queue,struct,sys,threading,time,traceback
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from trickster_helper.highlight import Reader,find_game,k,u
from trickster_helper.drill.defense import DrillDefense,DrillHealth
from trickster_helper.hunt.hunter import Hunter,monsters
from trickster_helper.hunt.control import line_clear
from trickster_helper.keymap import KeyMapper,show_editor
from trickster_helper.ui.overlay import GameOverlay
from trickster_helper.ui.hunt_editor import show_hunt_editor
from trickster_helper.navigation.geometry import safe_point,clear_of_players,clear_of_monsters
from trickster_helper.loot import LootCollector,DropTracker,LootApproach,pickup_ground_safe,ground_outside_self
from trickster_helper.navigation.portal_escape import clear_walk,exit_waypoint,route_entry

from trickster_helper.paths import APP_DIR
HERE=APP_DIR
LOG=HERE/'trickster_drill_macro_status.json'
ULONG_PTR=c.c_size_t
class MOUSEINPUT(c.Structure):
    _fields_=[('dx',w.LONG),('dy',w.LONG),('mouseData',w.DWORD),('dwFlags',w.DWORD),('time',w.DWORD),('dwExtraInfo',ULONG_PTR)]
class KEYBDINPUT(c.Structure):
    _fields_=[('wVk',w.WORD),('wScan',w.WORD),('dwFlags',w.DWORD),('time',w.DWORD),('dwExtraInfo',ULONG_PTR)]
class HARDWAREINPUT(c.Structure):
    _fields_=[('uMsg',w.DWORD),('wParamL',w.WORD),('wParamH',w.WORD)]
class INPUTUNION(c.Union):
    _fields_=[('mi',MOUSEINPUT),('ki',KEYBDINPUT),('hi',HARDWAREINPUT)]
class INPUT(c.Structure):
    _anonymous_=('value',)
    _fields_=[('type',w.DWORD),('value',INPUTUNION)]
u.SendInput.argtypes=[w.UINT,c.POINTER(INPUT),c.c_int];u.SendInput.restype=w.UINT
u.SetCursorPos.argtypes=[c.c_int,c.c_int]
u.RegisterHotKey.argtypes=[w.HWND,c.c_int,w.UINT,w.UINT]
u.UnregisterHotKey.argtypes=[w.HWND,c.c_int]
u.PeekMessageW.argtypes=[c.POINTER(w.MSG),w.HWND,w.UINT,w.UINT,w.UINT]
u.MapVirtualKeyW.argtypes=[w.UINT,w.UINT];u.MapVirtualKeyW.restype=w.UINT
u.FindWindowW.argtypes=[w.LPCWSTR,w.LPCWSTR];u.FindWindowW.restype=w.HWND
u.GetPropW.argtypes=[w.HWND,w.LPCWSTR];u.GetPropW.restype=w.HANDLE

class Game(Reader):
    def portal_regions(self,state):
        """Read occupied sRegion records from this stage's cTable<sRegion*>."""
        address=state['world']+0x18d8
        header=self.read(address,20)
        vtable,table,last,count,capacity=struct.unpack('<5I',header)
        if vtable!=self.base+0x9cb164 or count>capacity or capacity>8192:
            raise ValueError('맵 전환 구역 테이블 형식이 달라졌습니다.')
        regions=[]
        if count:
            if not table or last>=capacity or last+1<count:raise ValueError('맵 전환 구역 목록이 올바르지 않습니다.')
            entries=[ptr for ptr,_,_,valid in struct.iter_unpack('<4I',self.read(table,(last+1)*16)) if valid&255]
            if len(entries)!=count or not all(entries):raise ValueError('맵 전환 구역 목록이 변경 중입니다.')
            for ptr in entries:
                _,kind,dest,left,top,right,bottom,_=struct.unpack('<8i',self.read(ptr,32))
                if kind!=1 and not (kind in (0,9) and dest>0):continue
                if not (left<=right and top<=bottom):raise ValueError('맵 전환 구역 범위가 올바르지 않습니다.')
                regions.append((left,top,right,bottom,dest))
        if self.read(address,20)!=header or self.pointer(state['root']+0x1b88)!=state['map_index']:
            raise ValueError('맵 전환 중입니다. 잠시 후 드릴을 시작해 주세요.')
        return tuple(sorted(regions))

    def drill_equipment(self,actor,cached):
        equipped=self.pointer(actor+0x42b4)
        life=struct.unpack('<i',self.read(equipped+0x28,4))[0] if equipped else None
        return {'equipped_drill':equipped,'cached_drill':cached,'life':life,'drill_equipped':bool(equipped),
                'drill_swap_pending':bool(equipped and equipped!=cached)}
    def other_characters(self,state):
        table,mask=struct.unpack('<II',self.read(state['root']+0x38,8))
        if not table or mask>4095 or (mask+1)&mask:raise RuntimeError('캐릭터 목록 검증 실패')
        buckets=struct.unpack('<'+str(mask+1)+'I',self.read(table,(mask+1)*4));seen=set();players=[]
        for node in buckets:
            while node and node not in seen and len(seen)<2048:
                seen.add(node)
                try:
                    _,entry,node=struct.unpack('<III',self.read(node,12));actor=self.pointer(entry+8)
                    if actor==state['actor'] or not actor:continue
                    raw=self.read(actor,0x70)
                    kind=struct.unpack_from('<H',raw,0x3a)[0];owner=struct.unpack_from('<I',raw,0x64)[0]
                    x,y=struct.unpack_from('<hh',raw,0x6c)
                    if kind==1 and owner==state['root'] and x>=0 and y>=0:players.append((x,y))
                except (OSError,struct.error):break
        return players
    def crazy_status(self,root):
        manager=self.pointer(root+0x570)
        control=self.pointer(manager+0x1c98)
        if not control:return {'crazy_active':False,'crazy_remaining_ms':0,'gauge_visible':False}
        if self.pointer(control)!=self.base+0x9f5d5c:raise RuntimeError('크레이지 상태 구조 검증 실패')
        raw=self.read(control+0x454,0x1c)
        remaining=struct.unpack_from('<i',raw,0x18)[0]
        if not -1000<=remaining<=3600000:raise RuntimeError('크레이지 남은 시간 검증 실패')
        return {'crazy_active':raw[0x14]==1 and remaining>0,
                'crazy_remaining_ms':max(0,remaining),'gauge_visible':bool(raw[0])}
    def ground_items(self,state,radius=64):
        """Enumerate live actors through the game's actor hash table."""
        table,mask=struct.unpack('<II',self.read(state['root']+0x38,8))
        if not table or mask>4095 or (mask+1)&mask:raise RuntimeError('주변 아이템 테이블 검증 실패')
        buckets=struct.unpack('<'+str(mask+1)+'I',self.read(table,(mask+1)*4))
        seen=set();items=[];px,py=state['position']
        for node in buckets:
            while node and node not in seen and len(seen)<2048:
                seen.add(node)
                try:
                    _,entry,next_node=struct.unpack('<3I',self.read(node,12))
                    actor=self.pointer(entry+8)
                    if actor and self.pointer(actor)==self.base+0x9ddc9c:
                        raw=self.read(actor,0x224)
                        phase=struct.unpack_from('<i',raw,0x1c)[0]
                        owner=struct.unpack_from('<I',raw,0x64)[0]
                        ident=struct.unpack_from('<H',raw,0x38)[0]
                        x,y=struct.unpack_from('<hh',raw,0x6c)
                        item=self.pointer(actor+0x220)
                        ghost=bool(raw[0x180])
                        selectable=not ghost or bool(self.read(state['actor']+0x33dc,1)[0])
                        if selectable and phase>=0 and owner==state['root'] and not raw[0x184] and item and x>=0 and y>=0 and (radius is None or math.hypot(x-px,y-py)<=radius):
                            bounds=struct.unpack_from('<4h',raw,0x84)
                            if not (-256<=bounds[0]<bounds[2]<=256 and -256<=bounds[1]<bounds[3]<=256):bounds=(-28,-48,28,16)
                            items.append({'actor':actor,'id':ident,'position':(x,y),'bounds':bounds,'ghost':ghost})
                    node=next_node
                except (OSError,struct.error):break
        return items
    def animation_state(self,actor):
        from trickster_helper.hunt.control import decode_player_phase
        vtable=self.pointer(actor)
        if self.pointer(vtable+0x74)!=self.base+0x2c8cd0:raise RuntimeError('캐릭터 동작 상태 함수 검증 실패')
        index=self.pointer(actor+0x508)
        if index>8:raise RuntimeError('캐릭터 동작 스택 검증 실패')
        code=self.pointer(actor+0x4e8+index*16)
        movement=self.pointer(actor+0x178)
        transformed=bool(self.read(actor+0x3d3c,1)[0])
        return dict(actor_phase=decode_player_phase(code,movement,transformed),animation_code=code,
                    actor_lifecycle=self.pointer(actor+0x1c))
    def state(self):
        root=self.pointer(self.base+0xCF2C60)
        actor=self.pointer(root+0x568)
        world=self.pointer(self.pointer(root+0x384))
        drill=actor+0x67d4
        raw=self.read(drill,0x60)
        if struct.unpack_from('<I',raw)[0]!=self.base+0x9cabfc or struct.unpack_from('<I',raw,4)[0]!=root:
            raise RuntimeError('캐릭터/드릴 구조가 예상한 버전과 다릅니다.')
        phase=struct.unpack_from('<i',raw,0x24)[0]
        pressure=struct.unpack_from('<f',raw,0x28)[0]
        progress=struct.unpack_from('<f',raw,0x30)[0]*.25
        if not 0<=phase<=8 or not math.isfinite(pressure) or not -10<=pressure<=210:
            raise RuntimeError('드릴 상태값 검증에 실패했습니다.')
        param=struct.unpack_from('<I',raw,0x14)[0]
        band=struct.unpack('<h',self.read(param+0x12,2))[0] if param else 80
        item=struct.unpack_from('<I',raw,0xc)[0]
        equipment=self.drill_equipment(actor,item)
        mode_flags=struct.unpack('<H',self.read(actor+0x6790,2))[0]
        animation=self.animation_state(actor)
        return {'world':world,'map_index':self.pointer(root+0x1b88),'root':root,'actor':actor,'position':struct.unpack('<hh',self.read(actor+0x6c,4)),
            'camera':struct.unpack('<hh',self.read(root+0x560,4)),'actor_bounds':struct.unpack('<4h',self.read(actor+0x84,8)),
            'render':struct.unpack('<ii',self.read(self.base+0xCF9E50,8)),
            'phase':phase,'pressure':pressure,'progress':progress,'band':band,**equipment,
            'drill_mode':bool(mode_flags&0x0e),'mode_flags':mode_flags,**animation,
            **self.crazy_status(root)}
    def terrain(self,state):
        header=self.read(state['world']+0x18c4,20)
        table,last,count,capacity=struct.unpack_from('<4I',header,4)
        if not 0<count<=32 or last>=32:raise RuntimeError('지도 테이블 검증 실패')
        entries=self.read(table,(last+1)*16)
        for i in range(last+1):
            ptr,_,_,valid=struct.unpack_from('<4I',entries,i*16)
            if not valid&255:continue
            record=self.read(ptr,28)
            vtable,kind,grid,sx,sy,width,height=struct.unpack('<7I',record)
            if kind!=1:continue
            if vtable!=self.base+0x9cb12c or sx!=16 or sy!=16 or not 1<=width<=2048 or not 1<=height<=2048:
                raise RuntimeError('충돌 지도 형식이 예상과 다릅니다.')
            cells=self.read(grid,width*height)
            if len(cells)!=width*height or set(cells)-{0,1}:raise RuntimeError('충돌 지도 데이터 검증 실패')
            return Terrain(width,height,cells,state['position'])
        raise RuntimeError('현재 지도의 충돌 데이터를 찾지 못했습니다.')

class Terrain:
    def __init__(self,width,height,cells,position):
        self.width=width;self.height=height;self.cells=cells;self.portals=()
        origin=(position[0]//16,position[1]//16)
        if not self.walkable(origin):
            if 0<=origin[0]<width and 0<=origin[1]<height:
                adjacent=next(self.neighbors(origin),None)
                if adjacent is None:
                    floor=((i%width,i//width) for i,flag in enumerate(cells) if flag==0)
                    adjacent=min(floor,key=lambda p:(p[0]-origin[0])**2+(p[1]-origin[1])**2,default=None)
                origin=adjacent
            if origin is None or not self.walkable(origin):
                raise RuntimeError('현재 위치 주변의 이동 가능한 지형을 기다리는 중')
        self.reachable={origin};todo=deque([origin])
        while todo:
            node=todo.popleft()
            for nxt in self.neighbors(node):
                if nxt not in self.reachable:self.reachable.add(nxt);todo.append(nxt)
    def walkable(self,node):
        x,y=node
        return 0<=x<self.width and 0<=y<self.height and self.cells[y*self.width+x]==0

    def avoiding_portals(self,regions,position):
        if not regions:return self
        cells=bytearray(self.cells)
        # Include each tile touched by the trigger and two approach tiles.
        for left,top,right,bottom,_ in regions:
            x0=max(0,(left-32)//16);x1=min(self.width,(right+32)//16+1)
            if x1<=x0:continue
            for y in range(max(0,(top-32)//16),min(self.height,(bottom+32)//16+1)):
                cells[y*self.width+x0:y*self.width+x1]=bytes([1])*(x1-x0)
        start=tuple(v//16 for v in position)
        if cells[start[1]*self.width+start[0]]:
            if self.walkable(start):
                seed=exit_waypoint(self,regions,position,lambda p:not cells[p[1]*self.width+p[0]])
            else:
                options=(p for p in self.reachable if not cells[p[1]*self.width+p[0]])
                seed=min(options,key=lambda p:math.dist(start,p),default=None)
            if seed is None:raise ValueError('이 맵에는 포탈을 피해 드릴할 지점이 없습니다.')
            position=(seed[0]*16+8,seed[1]*16+8)
        result=Terrain(self.width,self.height,cells,position)
        result.portals=regions
        result.raw=self
        return result

    def in_portal_margin(self,position):
        tile=tuple(v//16 for v in position)
        return bool(self.portals and self.raw.walkable(tile) and not self.walkable(tile))

    def drill_segment_clear(self,start,point):
        return not self.portals or line_clear(self,tuple(v//16 for v in start),tuple(v//16 for v in point))
    def neighbors(self,node):
        x,y=node
        for dx,dy in [(1,0),(-1,0),(0,1),(0,-1),(1,1),(1,-1),(-1,1),(-1,-1)]:
            nxt=(x+dx,y+dy)
            if self.walkable(nxt) and (not dx or not dy or (self.walkable((x+dx,y)) and self.walkable((x,y+dy)))):yield nxt
    def route(self,spacing,position):
        stride=max(1,round(spacing/16));points=[]
        for y in range(0,self.height,stride):
            xs=range(0,self.width,stride) if (y//stride)%2==0 else range((self.width-1)//stride*stride,-1,-stride)
            for x in xs:
                if (x,y) in self.reachable:points.append((x,y))
        if not points:points=[min(self.reachable,key=lambda p:math.dist((p[0]*16+8,p[1]*16+8),position))]
        nearest=min(range(len(points)),key=lambda i:(points[i][0]*16+8-position[0])**2+(points[i][1]*16+8-position[1])**2)
        return points[nearest:]+points[:nearest]
    def path(self,start,goal):
        if start not in self.reachable or goal not in self.reachable:return []
        frontier=[(0,0,start)];cost={start:0};parent={};closed=set()
        while frontier:
            _,g,node=heapq.heappop(frontier)
            if node in closed:continue
            closed.add(node)
            if node==goal:
                out=[node]
                while node!=start:node=parent[node];out.append(node)
                return out[::-1]
            for nxt in self.neighbors(node):
                ng=g+(14 if nxt[0]!=node[0] and nxt[1]!=node[1] else 10)
                if ng<cost.get(nxt,10**12):
                    cost[nxt]=ng;parent[nxt]=node
                    dx,dy=abs(nxt[0]-goal[0]),abs(nxt[1]-goal[1])
                    heapq.heappush(frontier,(ng+10*max(dx,dy)+4*min(dx,dy),ng,nxt))
        return []

class CompletionRate:
    """Completions in the last minute of the current run, including travel and loot."""
    def __init__(self):
        self.started=None
        self.previous=0
        self.events=deque()
        self.rate=0.0
    def start(self,now,count):
        self.started=now
        self.previous=count
        self.events.clear()
        self.rate=0.0
    def sample(self,now,count):
        if self.started is None:return self.rate
        if count>self.previous:self.events.append((now,count-self.previous))
        self.previous=count
        while self.events and self.events[0][0]<=now-60:self.events.popleft()
        elapsed=min(60,now-self.started)
        self.rate=round(60*sum(delta for _,delta in self.events)/elapsed,1) if elapsed>0 else 0.0
        return self.rate

class PressureController:
    def __init__(self):self.held=False
    def update(self,phase,pressure,band):
        if phase not in range(2,7):self.held=False;return False
        band=min(180,max(12,band));lower=200-band
        low=lower+band*.30;high=lower+band*.65
        if pressure>=high:self.held=False
        elif pressure<=low:self.held=True
        return self.held


def instant_mode(state):
    # The bonus can begin while the previous ordinary gauge is still visible.
    # Finish that gauge normally; only use clicks once the gauge disappears.
    return bool(state.get('crazy_active') and not state.get('gauge_visible'))

def instant_completed(pending,state,now):
    if not pending or not pending.get('crazy') or now-pending['time']<.12:return False
    if state['phase']!=0:return False
    life_before=pending.get('life')
    life_after=state.get('life')
    durability_used=life_before is not None and life_after is not None and life_after<life_before
    return bool(pending.get('seen_request') or durability_used or pending.get('drop_seen'))

def request_completed(pending,state,now):
    """Empty ground can return directly from request to idle without a gauge."""
    if not pending or state['phase']!=0 or now-pending['time']<.08:return False
    if math.dist(pending['point'],state['position'])>28:return False
    before,after=pending.get('life'),state.get('life')
    return bool(pending.get('seen_request') or (before is not None and after is not None and after<before))

def workflow_phase(state,pending,was_active):
    phase=state['phase']
    if phase in (7,8) and state.get('life')==0 and not state.get('gauge_visible') and state['actor_phase'] in (0,1):
        return 0
    stale=phase in (7,8) and pending is None and not was_active and state['actor_phase'] in (0,1) and not state.get('gauge_visible',False)
    if stale and (not state['drill_mode'] or state.get('drill_swap_pending',False)):return 0
    return phase




class DrillModeGuard:
    """Debounce the game's mode bits and require acknowledgement of each D tap."""
    def __init__(self):self.reset()
    def reset(self):
        self.off_since=None;self.last_tap=None;self.retries=0
    def update(self,enabled,phase,actor_phase,now):
        if enabled or phase in range(1,9):
            restored=enabled and self.retries>0
            self.reset()
            return 'restored' if restored else 'ready'
        if self.off_since is None:self.off_since=now
        # The client's own D handler accepts only idle/walking characters.
        if actor_phase not in (0,1):
            return 'failed' if now-self.off_since>10 else 'wait'
        if now-self.off_since<.08:return 'wait'
        if self.last_tap is not None and now-self.last_tap<.6:return 'wait'
        if self.retries>=3:return 'failed'
        self.last_tap=now;self.retries+=1
        return 'tap'

class Mouse:
    def __init__(self,hwnd):self.hwnd=hwnd;self.held=False;self.release_pending=False;self.right_release_pending=False;self.release_keys=set();self.drill_map=None
    def allowed_click(self,world,state):
        if self.drill_map is None:return True
        map_id,terrain=self.drill_map
        return state['map_index']==map_id and terrain.drill_segment_clear(state['position'],world)
    def scaled_window(self):
        hwnd=u.FindWindowW('Window_Magpie_967EB565-6F73-4E94-AE53-00CC42592A22',None)
        return hwnd if hwnd and u.IsWindowVisible(hwnd) and u.GetPropW(hwnd,'Magpie.SrcHWND')==self.hwnd else None
    def foreground(self):
        foreground=u.GetForegroundWindow()
        return foreground==self.hwnd or bool(foreground and u.GetPropW(foreground,'Magpie.SrcHWND')==self.hwnd)
    def is_world_screen(self,point,state):
        x,y=point;rect=w.RECT();origin=w.POINT(0,0)
        if not u.GetClientRect(self.hwnd,c.byref(rect)) or rect.right<=0 or rect.bottom<=0:return False
        u.ClientToScreen(self.hwnd,c.byref(origin));scaled=self.scaled_window()
        if scaled:
            bounds=[c.c_ssize_t(u.GetPropW(scaled,'Magpie.'+name) or 0).value for name in ('SrcLeft','SrcTop','SrcRight','SrcBottom','DestLeft','DestTop','DestRight','DestBottom')]
            sl,st,sr,sb,dl,dt,dr,db=bounds
            if sr<=sl or sb<=st or dr<=dl or db<=dt:return False
            x=sl+(x-dl)*(sr-sl)/(dr-dl);y=st+(y-dt)*(sb-st)/(db-dt)
        rw,rh=state['render']
        return safe_point((x-origin.x)*rw/rect.right,(y-origin.y)*rh/rect.bottom,rw,rh)
    def button(self,down):
        if down==self.held:return
        if down and not self.foreground():raise PermissionError('게임이 전경 창이 아닙니다.')
        inp=INPUT(type=0);inp.mi.dwFlags=0x2 if down else 0x4
        if u.SendInput(1,c.byref(inp),c.sizeof(INPUT))!=1:
            if not down:self.release_pending=True;return
            raise c.WinError(c.get_last_error())
        self.held=down;self.release_pending=False
    def flush_releases(self):
        if self.release_pending:self.button(False)
        if self.right_release_pending:
            inp=INPUT(type=0);inp.mi.dwFlags=0x10
            if u.SendInput(1,c.byref(inp),c.sizeof(INPUT))==1:self.right_release_pending=False
        for key in list(self.release_keys):
            inp=INPUT(type=1);inp.ki.wScan=u.MapVirtualKeyW(key,0);inp.ki.dwFlags=0xa
            if u.SendInput(1,c.byref(inp),c.sizeof(INPUT))==1:self.release_keys.discard(key)
    def tap_key(self,vkey):
        if not self.foreground():raise PermissionError('게임이 전경 창이 아닙니다.')
        scan=u.MapVirtualKeyW(vkey,0)
        down=INPUT(type=1);down.ki.wScan=scan;down.ki.dwFlags=0x8
        up=INPUT(type=1);up.ki.wScan=scan;up.ki.dwFlags=0x8|0x2
        try:
            if u.SendInput(1,c.byref(down),c.sizeof(INPUT))!=1:raise c.WinError(c.get_last_error())
            time.sleep(.10 if vkey==0x5a else .045)
        finally:
            if u.SendInput(1,c.byref(up),c.sizeof(INPUT))!=1:
                self.release_keys.add(vkey);raise c.WinError(c.get_last_error())
    def move_to(self,world,state):
        if not self.foreground():raise PermissionError('게임이 전경 창이 아닙니다.')
        rw,rh=state['render'];cx,cy=state['camera'];x,y=world[0]-cx,world[1]-cy
        if not safe_point(x,y,rw,rh):raise RuntimeError('클릭 지점이 게임 UI 또는 화면 바깥에 있습니다.')
        rect=w.RECT();origin=w.POINT(0,0)
        u.GetClientRect(self.hwnd,c.byref(rect));u.ClientToScreen(self.hwnd,c.byref(origin))
        self.button(False)
        screen_x=origin.x+round(x*rect.right/rw);screen_y=origin.y+round(y*rect.bottom/rh)
        scaled=self.scaled_window()
        if scaled:
            bounds=[int(c.c_ssize_t(u.GetPropW(scaled,'Magpie.'+name) or 0).value) for name in ('SrcLeft','SrcTop','SrcRight','SrcBottom','DestLeft','DestTop','DestRight','DestBottom')]
            sl,st,sr,sb,dl,dt,dr,db=bounds
            if sr>sl and sb>st and dr>dl and db>dt:
                screen_x=round(dl+(screen_x-sl)*(dr-dl)/(sr-sl));screen_y=round(dt+(screen_y-st)*(db-dt)/(sb-st))
        if not u.SetCursorPos(screen_x,screen_y):raise c.WinError(c.get_last_error())
    def click(self,world,state,*,portal_exit=False,route_return=False):
        if route_return:
            if not self.drill_map:return False
            map_id,terrain=self.drill_map
            origin=tuple(v//16 for v in state['position'])
            if (map_id!=state['map_index'] or state['drill_mode'] or origin in terrain.reachable
                    or terrain.in_portal_margin(state['position']) or tuple(v//16 for v in world) not in terrain.reachable
                    or not clear_walk(terrain,state['position'],world,terrain.portals,leave_blocked_tile=True)):return False
        elif portal_exit:
            if not self.drill_map:return False
            map_id,terrain=self.drill_map
            if (map_id!=state['map_index'] or state['drill_mode'] or not terrain.in_portal_margin(state['position'])
                    or not clear_walk(terrain.raw,state['position'],world,terrain.portals)):return False
        elif not self.allowed_click(world,state):return False
        self.move_to(world,state)
        self.button(True);time.sleep(.045);self.button(False)
        return True
    def cancel_skill(self,state):
        # Right-click cancels ground targeting in this client (user confirmed).
        # Keep it over the same HUD-safe world area used for every other click.
        rw,rh=state['render'];cx,cy=state['camera']
        point=(cx+(245+rw-340)/2,cy+(155+rh-250)/2)
        self.move_to(point,state)
        if not self.foreground():raise PermissionError('게임이 전경 창이 아닙니다.')
        down=INPUT(type=0);down.mi.dwFlags=0x8
        up=INPUT(type=0);up.mi.dwFlags=0x10
        try:
            if u.SendInput(1,c.byref(down),c.sizeof(INPUT))!=1:raise c.WinError(c.get_last_error())
            time.sleep(.045)
        finally:
            if u.SendInput(1,c.byref(up),c.sizeof(INPUT))!=1:
                self.right_release_pending=True;raise c.WinError(c.get_last_error())
    def click_tracked(self,resolve,predict=True):
        """Let mouse-over refresh, tracking the same actor through preparation."""
        from trickster_helper.hunt.control import CursorIntercept
        predictor=CursorIntercept();latest=None;started=time.perf_counter()
        for step in range(4):
            point,state=resolve()
            if point is None:return False
            aimed=predictor.sample(point,state['camera'],time.perf_counter()) if predict else point
            rw,rh=state['render'];cx,cy=state['camera']
            if not safe_point(aimed[0]-cx,aimed[1]-cy,rw,rh):aimed=point
            if not self.allowed_click(aimed,state):return False
            self.move_to(aimed,state);latest=(aimed,state)
            if step<3:time.sleep(.02)
        if not self.foreground():return False
        self.last_tracked_click=dict(point=latest[0],camera=latest[1]['camera'],samples=4,prepare_ms=round((time.perf_counter()-started)*1000,2))
        self.button(True)
        try:time.sleep(.045)
        finally:self.button(False)
        return True

class Engine:
    def __init__(self,events):
        self.events=events;self.commands=queue.Queue();self.closed=False;self.running=False
        self.terrain=None;self.world=None;self.map_index=None;self.targets=[];self.index=0;self.attempts=0;self.skipped=0
        self.deferred_targets=set();self.route_spacing=32
        self.next_portal_check=0
        self.retry_at=0;self.wait_reason='';self.next_route_read=0;self.reset_drill_mode=False
        self.portal_escape=None
        self.completion_rate=CompletionRate()
        self.pending=None;self.was_active=False;self.ready_at=0;self.trial=None
        self.controller=PressureController();self.text='연결 중';self.last_log=0
        self.loot=None;self.loot_check_at=0;self.pickups=0;self.pickup_keys=0;self.loot_accounted=0;self.finish_trial=False
        self.crazy_events=0;self.instant_attempts=0;self.previous_crazy=False;self.cycle_instant=False
        self.mode_guard=DrillModeGuard();self.mode_restores=0
        self.mode='hunt';self.hunter=Hunter(self)
        self.keymapper=None
        self.hunt_editor_open=False;self.hunt_editor_error=''
        self.drop_tracker=DropTracker();self.loot_skipped=0;self.players=[];self.players_at=0;self.late_check_at=0
        self.overlay_info={}
        self.overlay_hwnd=0;self.loot_navigation=None;self.items_cache=[];self.items_cache_at=0
        self.last_state={};self.last_stop=None;self.stop_history=deque(maxlen=12)
        self.pickup_target=None
        self.drill_seen=None
        self.orphan_request_since=None
        self.defense=DrillDefense(self)
        self.drill_health=DrillHealth()
    def scan_items(self,state,now):
        if now>=self.items_cache_at:
            self.items_cache=self.game.ground_items(state,radius=None);self.items_cache_at=now+.04
        return self.items_cache
    def begin_drill_pickup(self,now,*,late=False):
        self.loot = LootCollector(now, quick=late)
        if not late:self.loot.minimum=now+.25
        self.loot_check_at = 0
        self.loot_accounted = 0
        self.loot_navigation = None

    def collect_drill_drops(self,state,now):
        if now < self.loot_check_at:
            return True
        self.loot_check_at = now + .04
        visible = self.scan_items(state,now)
        items = [item for item in self.drop_tracker.eligible(visible,now)
                 if math.dist(item['position'],state['position']) <= (160 if self.pending is None else 32)]
        near = self.loot.nearby(items,state['position'])
        moving_to_drop = self.loot_navigation is not None and state['actor_phase'] in (1,2)
        if near and moving_to_drop and now < self.loot_navigation[1].started + 4:
            return True
        if items and state['actor_phase'] not in (0,1,2):
            if now >= self.loot.deadline:
                self.drop_tracker.skip(items,now)
                self.loot_skipped += len(items)
            return True

        action = self.loot.step(now,near,visible=visible)
        confirmed = len(self.loot.picked)
        self.pickups += confirmed - self.loot_accounted
        self.loot_accounted = confirmed
        if action == 'key':
            self.mouse.tap_key(0x5a)
            self.pickup_keys += 1
            return True
        if action == 'wait' and (near or self.loot.missing):
            return True
        if action == 'skip':
            failed=self.loot.exhausted(near)
            self.drop_tracker.skip(failed,now)
            self.loot_skipped += len(failed)
            items = [item for item in items if item not in failed]
            if self.loot.nearby(items,state['position']):
                self.loot.focus=None
                return True

        if not near or action == 'skip':
            if items and self.pending is None:
                self.approach_drill_drop(state,now,items,visible)
                return True
            if action == 'wait':
                return True

        self.loot = None
        self.loot_navigation = None
        self.pickup_target = None
        self.ready_at = now
        if self.finish_trial:
            self.pause('3회 시범 및 자동 줍기 완료. 계속하려면 게임에서 Ctrl+Alt+F8.')
        return not self.running

    def approach_drill_drop(self,state,now,items,visible):
        target,self.loot_navigation=LootApproach.select(items,state['position'],self.loot_navigation,now)
        _,navigation=self.loot_navigation
        self.pickup_target = target
        if now - navigation.started >= 4:
            action,point = 'blocked',None
        else:
            action,point = navigation.step(now,state,target,self.terrain,self.players,close=True,drops=visible)
        if action == 'blocked':
            self.drop_tracker.skip([target],now)
            self.loot_skipped += 1
            self.loot_navigation = None
            self.pickup_target = None
            return
        # Give a newly reached drop its full Z retry window.
        self.loot.deadline = max(self.loot.deadline,now+1.4)
        if action == 'mode':
            self.mouse.tap_key(0x44)
        elif action == 'move' and not self.hunter.click_loot_ground(point,state,visible):
            navigation.cancel_move(point,now)
    def notify(self,text):self.text=text;self.events.put(('message',text))
    @property
    def continuous_drill(self):
        return self.mode=='drill' and self.running and self.trial is None

    def wait_or_pause(self,text,delay=.6):
        if not self.continuous_drill:
            self.pause(text);return
        self.mouse.button(False);self.controller.held=False
        self.pending=None;self.was_active=False;self.cycle_instant=False;self.mode_guard.reset()
        self.retry_at=time.monotonic()+delay
        if self.wait_reason!=text:self.notify(text)
        self.wait_reason=text

    def pause(self,text):
        self.retry_at=0;self.wait_reason='';self.reset_drill_mode=False
        if self.running:
            self.completion_rate.sample(time.monotonic(),self.attempts)
            self.completion_rate.started=None
            self.last_stop={'message':text,'time':time.time(),'attempts':self.attempts,'position':self.last_state.get('position'),'phase':self.last_state.get('phase'),'actor_phase':self.last_state.get('actor_phase'),'pickup_target':self.pickup_target}
            self.stop_history.append(self.last_stop.copy())
        self.running=False;self.pending=None;self.loot=None;self.mode_guard.reset();self.mouse.button(False);self.controller.held=False;self.notify(text)
    def prepare(self,spacing,state=None):
        if state is None:state=self.game.state()
        terrain=self.game.terrain(state)
        if self.mode=='drill':
            terrain=terrain.avoiding_portals(self.game.portal_regions(state),state['position'])
        targets=terrain.route(spacing,state['position'])
        self.terrain=terrain;self.targets=targets;self.route_spacing=spacing;self.deferred_targets.clear()
        self.world=state['world'];self.map_index=state['map_index'];self.index=0
        self.mouse.drill_map=(self.map_index,terrain) if self.mode=='drill' else None
        self.next_portal_check=time.monotonic()+1
        self.attempts=0;self.skipped=0;self.pending=None;self.defense=DrillDefense(self)
        self.pickups=0;self.pickup_keys=0;self.loot=None
        self.drop_tracker=DropTracker();self.loot_skipped=0
        self.loot_navigation=None;self.items_cache_at=0
        self.crazy_events=0;self.instant_attempts=0;self.previous_crazy=False
        self.events.put(('terrain',(self.terrain,self.targets,state['position'])))
        self.notify(f'준비 완료: {len(self.targets):,}개 지점 / 이동 가능 영역 {len(self.terrain.reachable):,}칸. 게임에서 Ctrl+Alt+F8. 드릴 모드는 자동 전환합니다.')
        if self.mode=='hunt':self.hunter.prepare(state)
    def defer_drill_target(self,now):
        self.deferred_targets.add(self.targets[self.index])
        self.skipped=len(self.deferred_targets);self.index+=1
        self.pending=None;self.ready_at=now

    def refresh_drill_portals(self,state,now,*,rebuild=False):
        if not rebuild and now<self.next_portal_check:return
        self.next_portal_check=now+1
        regions=self.game.portal_regions(state)
        if not rebuild and regions==self.terrain.portals:return
        terrain=self.game.terrain(state).avoiding_portals(regions,state['position'])
        route=terrain.route(self.route_spacing,state['position'])
        allowed=set(route);known=set(self.targets)
        visited=[p for p in self.targets[:self.index] if p in allowed]
        remaining=[p for p in self.targets[self.index:] if p in allowed]
        self.targets[:]=visited+remaining+[p for p in route if p not in known]
        self.index=len(visited);self.deferred_targets.intersection_update(visited)
        self.skipped=len(self.deferred_targets)
        self.terrain=terrain;self.mouse.drill_map=(self.map_index,terrain)
        if self.defense.hunter:
            self.defense.hunter.planner.terrain=terrain;self.defense.hunter.path_goal=None
        if self.pending and not terrain.drill_segment_clear(state['position'],self.pending['point']):
            self.pending=None
        self.events.put(('terrain',(terrain,self.targets,state['position'])))

    def resume_drill_route(self,state):
        start=tuple(v//16 for v in state['position'])
        if state['world']!=self.world or state['map_index']!=self.map_index:
            self.prepare(self.route_spacing)
            return
        if (self.game.portal_regions(state)!=self.terrain.portals or
                (start not in self.terrain.reachable and not self.terrain.in_portal_margin(state['position']))):
            self.refresh_drill_portals(state,time.monotonic(),rebuild=True)
        if self.index<len(self.targets):return
        self.repeat_route(start)

    def repeat_route(self,start):
        # Preserve confirmed sites across retries. A fresh pass after genuine
        # completion starts at the nearest site in the existing sweep order.
        completed=[];retry=[]
        for point in self.targets:
            if self.deferred_targets and point not in self.deferred_targets:completed.append(point)
            else:retry.append(point)
        first=min(range(len(retry)),key=lambda i:math.dist(start,retry[i]))
        self.targets[:]=completed+retry[first:]+retry[:first]
        self.index=len(completed);self.deferred_targets.clear();self.skipped=0

    def toggle(self,trial=None):
        if self.running:self.pause('일시정지 — Ctrl+Alt+F8로 재개');return
        continuous=self.mode=='drill' and trial is None
        if not self.terrain and not continuous:self.notify('먼저 [지도 읽기 / 경로 준비]를 누르세요.');return
        if not self.mouse.foreground() and not continuous:self.notify('게임 창을 클릭한 뒤 Ctrl+Alt+F8을 누르세요.');return
        if self.mode == 'hunt':
            try:
                self.hunter.inspect_skills(self.game.state())
            except (OSError,ValueError,RuntimeError,struct.error) as exc:
                self.notify(f'현재 퀵슬롯을 읽지 못했습니다. {exc}')
                return
        elif not continuous:
            try:self.resume_drill_route(self.game.state())
            except (OSError,ValueError,RuntimeError,struct.error) as exc:
                self.notify(f'현재 위치에서 드릴 경로를 준비할 수 없습니다. {exc}');return
        self.trial=trial;self.trial_start=self.attempts;self.running=True;self.pending=None
        self.portal_escape=None
        self.last_stop=None
        self.was_active=False;self.controller.held=False;self.ready_at=time.monotonic()+.3
        self.loot=None;self.loot_check_at=0;self.loot_accounted=0;self.finish_trial=False
        self.cycle_instant=False
        self.mode_guard.reset()
        if self.mode=='hunt':
            self.hunter.reset();self.trial_start=self.hunter.kills;self.loot=None
        else:self.defense=DrillDefense(self);self.drill_health=DrillHealth()
        self.completion_rate.start(time.monotonic(),self.trial_start)
        self.notify('3회 시범 실행 중' if trial else '전체 지도 순회 중')
    def return_to_route(self,state,now,*,portal):
        pos=tuple(state['position'])
        if self.portal_escape is None:
            self.mouse.button(False);self.controller.held=False
            self.pending=None;self.was_active=False;self.cycle_instant=False
            self.portal_escape=dict(next_input=0,waypoint=None,position=pos,progress=now,blocked={})
            self.notify('포탈 주변에서 벗어나는 중' if portal else '이동 가능한 순회 영역으로 복귀 중')
        escape=self.portal_escape
        if state.get('gauge_visible') and 2<=state['phase']<=6:
            self.mouse.button(self.controller.update(state['phase'],state['pressure'],state['band']))
            return
        if self.controller.held:
            self.mouse.button(False);self.controller.held=False
        if now<escape['next_input'] or state['actor_phase'] not in (0,1,2):return
        if state['drill_mode']:
            if state['actor_phase'] in (0,1):
                self.mouse.tap_key(0x44);escape['next_input']=now+.65
            return
        if math.dist(pos,escape['position'])>=4:
            escape.update(position=pos,progress=now)
        previous=escape['waypoint']
        if previous and math.dist(pos,previous)>10:
            if now-escape['progress']<1:return
            escape['blocked'][previous]=now+4
        escape['next_input']=now+.3
        escape['blocked']={p:t for p,t in escape['blocked'].items() if t>now}
        players=self.game.other_characters(state);mobs=monsters(self.game,state);drops=self.scan_items(state,now)
        cx,cy=state['camera']
        def clickable(point):
            return (point not in escape['blocked'] and safe_point(point[0]-cx,point[1]-cy,*state['render'])
                    and ground_outside_self(point,state) and clear_of_players(point,players)
                    and clear_of_monsters(point,mobs) and pickup_ground_safe(point,drops))
        terrain=self.terrain
        if portal:
            point=exit_waypoint(terrain.raw,terrain.portals,pos,terrain.walkable,clickable)
        else:
            point=route_entry(terrain,pos,clickable)
        escape['waypoint']=None
        if point and self.mouse.click(point,state,**({'portal_exit':True} if portal else {'route_return':True})):
            escape.update(waypoint=point,position=pos,progress=now)

    def orphan_request(self,state,phase,now):
        """A drill request (phase 1) that no longer belongs to this run.

        Defense, pauses and retries drop ``pending`` while the client may still
        report the abandoned request. Waiting on it never ends: with drill mode
        off nothing can finish it, so re-enable the mode now; with drill mode on
        an idle character is not walking to or drilling the spot any more.
        """
        if (phase!=1 or self.pending is not None or self.was_active or state.get('gauge_visible')
                or state['actor_phase'] not in (0,1,2)):
            self.orphan_request_since=None;return phase
        if not state['drill_mode']:return 0
        if state['actor_phase']!=0:
            self.orphan_request_since=None;return phase
        if self.orphan_request_since is None:self.orphan_request_since=now
        return 0 if now-self.orphan_request_since>=1.0 else phase

    def tick(self,state):
        previous=self.last_state;self.last_state=state
        now=time.monotonic()
        if self.continuous_drill:
            if not self.mouse.foreground():
                self.wait_or_pause('게임 창 활성화 대기');return
            if now<self.retry_at:
                if (self.wait_reason in ('드릴 수명이 없어 교체 대기 중','드릴 장착 대기 중')
                        and (state['world'],state['map_index'])==(self.world,self.map_index)):
                    self.drill_health.check(self,state,now)
                return
            if self.wait_reason=='직접 입력 대기' and now-getattr(self.keymapper,'last_physical_input',0)<3:return
        if state['world']!=self.world or state['map_index']!=self.map_index:
            if self.continuous_drill:
                self.mouse.button(False);self.controller.held=False
                count=self.attempts
                self.prepare(self.route_spacing,state)
                self.attempts=count;self.was_active=False;self.finish_trial=False
                self.portal_escape=None;self.mode_guard.reset();self.reset_drill_mode=False
                self.notify('맵 변경 확인 · 현재 맵에서 순회 재개');return
            self.pause('맵이 바뀌어 정지했습니다. 새 지도에서 경로를 다시 준비하세요.')
            self.last_stop.update(from_map=self.map_index,to_map=state['map_index'],from_position=previous.get('position'))
            self.stop_history[-1].update(self.last_stop)
            return
        if not self.mouse.foreground():self.wait_or_pause('게임 창 활성화 대기');return
        if self.mode=='hunt':self.hunter.tick(state,now);return
        if self.drill_health.check(self,state,now):return
        try:self.refresh_drill_portals(state,now)
        except (OSError,ValueError,RuntimeError,struct.error) as exc:
            self.wait_or_pause(f'포탈 경로 다시 확인 중 · {exc}');return
        if self.terrain.portals and self.terrain.in_portal_margin(state['position']):
            self.return_to_route(state,now,portal=True);return
        tile=tuple(v//16 for v in state['position'])
        if hasattr(self.terrain,'reachable') and tile not in self.terrain.reachable:
            if not self.terrain.walkable(tile) and self.portal_escape is None:
                self.next_route_read=now+2
            if now>=self.next_route_read:
                self.next_route_read=now+2
                self.refresh_drill_portals(state,now,rebuild=True)
            if self.terrain.in_portal_margin(state['position']):
                self.return_to_route(state,now,portal=True);return
            if tile not in self.terrain.reachable:
                self.return_to_route(state,now,portal=False);return
        if self.portal_escape is not None:
            self.mouse.button(False);self.controller.held=False
            if tuple(v//16 for v in state['position']) not in self.terrain.reachable:
                self.refresh_drill_portals(state,now,rebuild=True)
            self.portal_escape=None;self.mode_guard.reset();self.ready_at=now
            if self.defense.hunter and self.defense.anchor and self.terrain.in_portal_margin(self.defense.anchor):
                self.defense.anchor=tuple(state['position'])
                self.defense.hunter.defense_anchor=self.defense.anchor
            self.notify('순회 영역 복귀 확인 · 드릴 재개')
        if self.reset_drill_mode:
            if not state['drill_mode'] or state['phase']==0:self.reset_drill_mode=False
            elif not state.get('gauge_visible') and state['actor_phase'] in (0,1):
                self.mouse.tap_key(0x44);self.retry_at=now+.7;return
        if self.defense.stage!='idle' or state['phase']!=0:
            defense_state=dict(state)
            if state['phase'] in (7,8) and not state.get('gauge_visible',False):defense_state['phase']=0
            if self.defense.tick(defense_state,now,allow_start=True):return
        if not self.mouse.foreground():self.wait_or_pause('게임 창 활성화 대기');return
        phase=self.orphan_request(state,workflow_phase(state,self.pending,self.was_active),now)
        state['workflow_phase']=phase
        crazy=bool(state.get('crazy_active'))
        if crazy and not self.previous_crazy:self.crazy_events+=1
        self.previous_crazy=crazy
        if self.pending and self.pending.get('wait_phase')!=phase:
            self.pending['wait_phase']=phase;self.pending['phase_since']=now
        if self.pending and phase==1:self.pending['seen_request']=True
        if self.pending and self.pending.get('crazy') and phase==0 and now-self.pending['time']>=.15:
            px,py=state['position'];tx,ty=self.pending['point']
            if math.hypot(px-tx,py-ty)<=24 and now>=self.pending.get('drop_check_at',0):
                before=self.pending.get('items_before',set())
                self.pending['drop_seen']=any((item['actor'],item['id']) not in before
                                              for item in self.game.ground_items(state,radius=48))
                self.pending['drop_check_at']=now+.12
        if instant_completed(self.pending,state,now):
            self.was_active=True;self.cycle_instant=True
        if request_completed(self.pending,state,now):self.was_active=True
        if (phase==0 and state['phase'] in (7,8) and state.get('life')==0 and self.pending
                and (self.pending.get('life') or 0)>0 and math.dist(self.pending['point'],state['position'])<=28):
            self.was_active=True
        if 2<=phase<=6:
            if self.pending is None:
                # Starting/resuming during a gauge still needs a pre-drop scope.
                self.pending={'point':state['position'],'time':now,'life':state.get('life'),'seen_request':True,
                    'items_before':{(i['actor'],i['id']) for i in self.scan_items(state,now)},'crazy':crazy,
                    'instant_pulsed':False,'distance':0,'moved':now,'retry':0}
            self.was_active=True;self.active_at=now
            if instant_mode(state):
                self.cycle_instant=True;self.mouse.button(False);self.controller.held=False
                if self.pending and not self.pending.get('instant_pulsed'):
                    self.mouse.click(self.pending['point'],state);self.pending['instant_pulsed']=True
                return
            # The bonus may expire on the last click. The ordinary gauge takes
            # priority immediately when it returns.
            self.cycle_instant=False
            self.mouse.button(self.controller.update(phase,state['pressure'],state['band']))
            return
        self.mouse.button(False);self.controller.held=False
        if phase in (1,7,8):
            if self.pending and self.pending.get('crazy') and phase in (7,8):
                self.was_active=True;self.cycle_instant=True
            if self.pending and now-self.pending.get('phase_since',now)>8:
                self.reset_drill_mode=True;self.wait_or_pause('드릴 응답 지연 · 모드 복구 대기')
            return
        if now>=self.players_at:self.players=self.game.other_characters(state);self.players_at=now+.15
        if self.was_active:
            self.was_active=False;self.attempts+=1;self.ready_at=now
            if self.cycle_instant:self.instant_attempts+=1
            self.events.put(('attempt',self.attempts))
            if self.pending:
                if self.index<len(self.targets):
                    gx,gy=self.targets[self.index];px,py=state['position']
                    if math.hypot(px-(gx*16+8),py-(gy*16+8))<=20:self.index+=1
                self.drop_tracker.add(state['position'],self.pending.get('items_before',set()),now)
            self.pending=None
            self.begin_drill_pickup(now)
            self.cycle_instant=False
            self.finish_trial=bool(self.trial and self.attempts-self.trial_start>=self.trial)
        if self.defense.tick(state,now,allow_start=True):return
        if self.loot and self.collect_drill_drops(state,now):return
        if now>=self.late_check_at:
            self.late_check_at=now+.10
            if (self.drop_tracker.scopes or self.drop_tracker.tracked) and any(
                math.dist(i['position'],state['position']) <= (160 if self.pending is None else 32)
                for i in self.drop_tracker.eligible(self.scan_items(state,now),now)
            ):
                self.begin_drill_pickup(now,late=True);return
        if now<self.ready_at:return
        if state['life'] is not None and state['life']<=0:self.wait_or_pause('드릴 수명이 없어 교체 대기 중');return
        if not state['drill_equipped']:self.wait_or_pause('드릴 장착 대기 중');return
        if self.wait_reason:
            self.wait_reason='';self.notify('조건 회복 · 드릴 순회 재개')
        equipped=state.get('equipped_drill')
        if equipped and equipped!=self.drill_seen:
            self.drill_seen=equipped;self.pending=None;self.mode_guard.reset()
            if state.get('drill_swap_pending') and state['drill_mode']:
                self.mouse.tap_key(0x44);self.ready_at=now+.12;self.notify('교체한 드릴을 다시 확인하는 중');return
        action=self.mode_guard.update(state['drill_mode'],phase,state['actor_phase'],now)
        if action=='tap':
            self.mouse.button(False);self.controller.held=False
            self.mouse.tap_key(0x44)
            self.pending=None;self.ready_at=now+.08
            self.notify(f'드릴 모드 자동 복구 중 ({self.mode_guard.retries}/3)')
            return
        if action=='wait':return
        if action=='failed':
            self.wait_or_pause('드릴 모드 전환 재시도 대기');return
        if action=='restored':
            self.mode_restores+=1
            self.notify('드릴 모드 복구 확인 — '+('3회 시범 실행 중' if self.trial else '전체 지도 순회 중'))
        if self.pending:
            px,py=state['position'];tx,ty=self.pending['point'];distance=math.hypot(px-tx,py-ty)
            if not clear_of_players((tx,ty),self.players):
                self.defer_drill_target(now);return
            if distance<self.pending['distance']-4:
                self.pending['distance']=distance;self.pending['moved']=now
            if distance<=20 and now-self.pending['time']>.7:
                if self.pending['retry']==0:
                    if self.mouse.click(self.pending['point'],state) is False:
                        self.defer_drill_target(now);return
                    self.pending['retry']=1;self.pending['time']=now
                else:self.defer_drill_target(now);return
            elif now-self.pending['moved']>1.5:
                self.defer_drill_target(now)
            return
        if self.index>=len(self.targets):
            if self.continuous_drill:
                self.repeat_route(tile);self.ready_at=now+.3;return
            if self.deferred_targets:
                self.pause(f'순회 미완료 · 남은 지점 {len(self.deferred_targets):,}곳. 드릴 시작을 누르면 현재 위치에서 다시 시도합니다.')
            else:self.pause('이동 가능한 지도 영역의 순회를 마쳤습니다.')
            return
        goal=self.targets[self.index];px,py=state['position'];start=(px//16,py//16)
        if not clear_of_players((goal[0]*16+8,goal[1]*16+8),self.players):
            self.defer_drill_target(now);return
        path=self.terrain.path(start,goal)
        if len(path)>7:
            # At a row boundary a wall can make the next survey point a long
            # detour. Visit a nearby remaining point first without losing it.
            best_index=self.index
            for index in range(self.index+1,min(self.index+9,len(self.targets))):
                tile=self.targets[index]
                point=(tile[0]*16+8,tile[1]*16+8)
                if math.dist((px,py),point)>96 or not clear_of_players(point,self.players):continue
                alternative=self.terrain.path(start,tile)
                if alternative and len(alternative)+2<len(path):
                    path=alternative;best_index=index
            if best_index!=self.index:
                self.targets[self.index],self.targets[best_index]=self.targets[best_index],goal
                goal=self.targets[self.index]
        if not path:self.defer_drill_target(now);return
        candidate=None;rw,rh=state['render'];cx,cy=state['camera']
        for tile in path[1:] or [goal]:
            point=(tile[0]*16+8,tile[1]*16+8)
            if math.hypot(point[0]-px,point[1]-py)>96:break
            if (safe_point(point[0]-cx,point[1]-cy,rw,rh) and clear_of_players(point,self.players)
                and (not self.terrain.portals or self.terrain.drill_segment_clear((px,py),point))):candidate=point
        if candidate is None:
            # At a map boundary the avatar can be underneath the HUD. Rebase
            # to a visible safe target rather than ending the sweep after one drill.
            visible=[i for i in range(self.index,len(self.targets)) if safe_point(self.targets[i][0]*16+8-cx,self.targets[i][1]*16+8-cy,rw,rh)
                     and clear_of_players((self.targets[i][0]*16+8,self.targets[i][1]*16+8),self.players)]
            if visible:
                new_index=min(visible,key=lambda i:math.dist((self.targets[i][0]*16+8,self.targets[i][1]*16+8),(px,py)))
                goal=self.targets[new_index];path=self.terrain.path(start,goal)
                for tile in path[1:] or path:
                    point=(tile[0]*16+8,tile[1]*16+8)
                    if math.dist(point,(px,py))>320:break
                    if (safe_point(point[0]-cx,point[1]-cy,rw,rh) and clear_of_players(point,self.players)
                        and (not self.terrain.portals or self.terrain.drill_segment_clear((px,py),point))):candidate=point;break
                if candidate:
                    self.targets[self.index],self.targets[new_index]=goal,self.targets[self.index]
            if candidate is None:
                self.defer_drill_target(now);self.wait_or_pause('화면에서 클릭 가능한 다음 지점 탐색 중');return
        before={(item['actor'],item['id']) for item in self.scan_items(state,now)}
        if self.mouse.click(candidate,state) is False:
            self.defer_drill_target(now);return
        self.pending={'point':candidate,'time':now,'moved':now,'distance':math.hypot(candidate[0]-px,candidate[1]-py),'retry':0,
                      'crazy':crazy,'life':state.get('life'),'seen_request':False,'instant_pulsed':False,'drop_seen':False,'items_before':before}
    def run(self):
        try:
            self.hwnd,pid=find_game();self.game=Game(pid);self.mouse=Mouse(self.hwnd)
            try:self.prepare(32)
            except (OSError,ValueError,RuntimeError,struct.error):
                if self.mode!='drill':raise
                self.notify('지형 준비 대기 · 드릴 시작 시 자동으로 다시 확인합니다.')
            registered=[]
            for ident,key,mods in [(1,0x77,0x4003),(2,0x78,0x4003),(3,0x79,0x4000)]:
                if not u.RegisterHotKey(None,ident,mods,key):raise RuntimeError(f'F{key-0x6f} 단축키 등록에 실패했습니다. 다른 매크로를 종료하세요.')
                registered.append(ident)
            while not self.closed:
                while not self.commands.empty():
                    cmd,value=self.commands.get()
                    try:
                        if cmd=='prepare':
                            self.wait_or_pause('지형 읽는 중');self.world=None;self.route_spacing=value
                            if not self.continuous_drill:self.prepare(value)
                        elif cmd=='pause':self.pause('정지 — 마우스 버튼 해제됨')
                        elif cmd=='manual_pause':
                            if self.continuous_drill:self.wait_or_pause('직접 입력 대기',3)
                            else:self.pause('직접 조작으로 일시정지 — '+(self.keymapper.last_input_reason if self.keymapper else '입력 감지'))
                        elif cmd=='hunt_refresh':
                            self.wait_or_pause('사냥 스킬 정보 읽는 중');self.hunter.inspect_skills(self.game.state());self.notify('사냥 스킬 정보를 읽었습니다. 사용 스킬을 설정하세요.')
                        elif cmd=='hunt_apply':
                            self.wait_or_pause('사냥 설정을 적용했습니다.');self.hunter.apply_settings(value)
                        elif cmd=='mode':
                            self.pause('동작 모드 변경');self.mode=value;self.hunter=Hunter(self);self.prepare(32)
                        elif cmd=='activity':
                            mode,trial=value
                            if self.running and self.mode==mode and not trial:self.pause('오버레이에서 일시정지했습니다.')
                            else:
                                if self.mode!=mode:
                                    self.pause('동작 모드 변경');self.mode=mode;self.hunter=Hunter(self)
                                    if mode=='drill' and not trial:self.world=None
                                    else:self.prepare(32)
                                    self.events.put(('mode',mode))
                                elif mode!='drill' or trial:
                                    current=self.game.state()
                                    if current['world']!=self.world or current['map_index']!=self.map_index:self.prepare(32)
                                if self.running:self.pause('시범 실행 준비')
                                self.toggle(trial)
                        elif cmd=='keys':
                            if self.keymapper:self.keymapper.set_enabled(not self.keymapper.enabled)
                        elif cmd=='emergency':
                            self.pause('긴급정지 — 마우스 버튼 해제됨')
                            if self.keymapper:self.keymapper.set_enabled(False)
                        elif cmd=='close':self.closed=True
                    except (OSError,ValueError,RuntimeError,struct.error) as exc:
                        self.wait_or_pause('요청한 작업 재확인 · '+str(exc))
                message=w.MSG()
                while u.PeekMessageW(c.byref(message),None,0,0,1):
                    if message.message==0x312:
                        if message.wParam==3:
                            self.pause('긴급정지 — 마우스 버튼 해제됨')
                            if self.keymapper:self.keymapper.set_enabled(False)
                        elif message.wParam==2:self.toggle(3)
                        elif message.wParam==1:self.toggle()
                if self.closed:break
                try:
                    if not u.IsWindow(self.hwnd):
                        if not self.continuous_drill:self.pause('게임 창이 닫혔습니다.');break
                        self.wait_or_pause('게임 창 다시 연결 대기')
                        hwnd,pid=find_game()
                        game=Game(pid)
                        self.game.close();self.game=game;self.hwnd=hwnd;self.mouse=Mouse(hwnd)
                        self.world=None
                    self.mouse.flush_releases()
                    state=self.game.state()
                    if self.running:self.tick(state)
                    else:self.last_state=state
                except (OSError,ValueError,RuntimeError,struct.error) as exc:
                    self.wait_or_pause('게임 상태 또는 입력 재시도 대기 · '+str(exc))
                    state=self.last_state
                    time.sleep(.2)
                if time.monotonic()-self.last_log>.25:
                    report={'running':self.running,'mode':self.mode,**self.hunter.report(),**self.defense.report(),'message':self.text,'attempts':self.attempts,'target_index':self.index,
                        'keymap_enabled':bool(self.keymapper and self.keymapper.enabled),'keymap_count':len(self.keymapper.rules) if self.keymapper else 0,
                        'keymap_error':self.keymapper.error if self.keymapper else '',
                        'manual_input_guard':bool(self.keymapper and self.keymapper.mouse_guard_installed),
                        'last_stop':self.last_stop,'stop_history':list(self.stop_history),
                        'pickup_target':self.pickup_target,'completions_per_minute':self.completion_rate.sample(time.monotonic(),self.attempts),
                        'trial_limit':self.trial,'trial_start_count':getattr(self,'trial_start',0),
                        'drill_portal_regions':self.terrain.portals if self.mode=='drill' and self.terrain else (),
                        'drill_health':self.drill_health.health,'drill_health_events':list(self.drill_health.events),
                        'drill_health_error':self.drill_health.error,
                        'drill_wait_reason':self.wait_reason,
                        'drill_portal_escape':self.portal_escape['waypoint'] if self.portal_escape else None,
                        'last_mouse_event':self.keymapper.last_mouse_event if self.keymapper else {},
                        'overlay':self.overlay_info,
                        'hunt_editor_open':self.hunt_editor_open,'hunt_editor_error':self.hunt_editor_error,
                        'target_count':len(self.targets),'surveyed_sites':self.index-len(self.deferred_targets),
                        'skipped':self.skipped,'mouse_held':self.mouse.held,
                        'pickups':self.pickups,'pickup_keys':self.pickup_keys,'collecting':self.loot is not None,
                        'loot_skipped':self.loot_skipped,'nearby_characters':len(self.players),
                        'crazy_events':self.crazy_events,'instant_attempts':self.instant_attempts,
                        'mode_restores':self.mode_restores,'mode_restore_retries':self.mode_guard.retries,
                        'overlay_pid':os.getpid(),'time':time.time(),**state}
                    LOG.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');self.events.put(('state',report));self.last_log=time.monotonic()
                time.sleep(.015)
        except Exception:
            self.events.put(('error',traceback.format_exc()))
            LOG.write_text(json.dumps({'running':False,'error':traceback.format_exc()},ensure_ascii=False,indent=2),encoding='utf-8')
        finally:
            for ident in locals().get('registered',[]):u.UnregisterHotKey(None,ident)
            if hasattr(self,'mouse'):
                try:self.mouse.button(False);self.mouse.flush_releases()
                except OSError:pass
            if hasattr(self,'game'):self.game.close()

def main():
    if not c.windll.shell32.IsUserAnAdmin():raise RuntimeError('관리자 권한으로 실행하세요.')
    k.CreateMutexW.argtypes=[c.c_void_p,w.BOOL,w.LPCWSTR];k.CreateMutexW.restype=w.HANDLE
    mutex=k.CreateMutexW(None,True,'Local\\TricksterMemoryDrillMacro')
    if not mutex:raise c.WinError(c.get_last_error())
    if c.get_last_error()==183:
        k.CloseHandle(mutex)
        return
    u.SetProcessDPIAware()
    root=tk.Tk();root.title('Trickster 자동 사냥 / 드릴 — 메모리 기반');root.geometry('680x610')
    events=queue.Queue();engine=Engine(events);worker=threading.Thread(target=engine.run,daemon=True)
    if '--drill' in sys.argv:engine.mode='drill'
    if engine.mode=='drill' and '--continue-drill' in sys.argv:
        engine.commands.put(('activity',('drill',None)))
    keymapper=KeyMapper(lambda:engine.commands.put(('manual_pause',None)),lambda:engine.overlay_hwnd,
        lambda x,y:bool(hasattr(engine,'mouse') and engine.last_state and engine.mouse.is_world_screen((x,y),engine.last_state)));engine.keymapper=keymapper
    if '--keys-on' in sys.argv:keymapper.set_enabled(True)
    frame=ttk.Frame(root,padding=14);frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='자동 사냥 / 드릴 · 회복약 · 스킬 · 자동 줍기',font=('Malgun Gothic',15,'bold')).pack(anchor='w')
    ttk.Label(frame,text='게임에서 Ctrl+Alt+F9로 3회 확인 / Ctrl+Alt+F8 연속 실행 · F10 정지').pack(anchor='w',pady=8)
    modes=ttk.Combobox(frame,values=['자동 사냥','자동 드릴'],state='readonly',width=18);modes.current(1 if engine.mode=='drill' else 0);modes.pack(anchor='w',pady=4)
    modes.bind('<<ComboboxSelected>>',lambda event:engine.commands.put(('mode','hunt' if modes.current()==0 else 'drill')))
    ttk.Button(frame,text='키 설정 — 원하는 키로 변경',command=lambda:show_editor(root,keymapper)).pack(anchor='w',pady=4)
    ttk.Button(frame,text='사냥 설정 — 동선 / 공격 / 버프',command=lambda:show_hunt_editor(root,engine)).pack(anchor='w',pady=3)
    overlay=GameOverlay(root,engine)
    ttk.Button(frame,text='인게임 토글 패널 표시',command=lambda:overlay.set_visible(True)).pack(anchor='w',pady=3)
    row=ttk.Frame(frame);row.pack(fill='x');ttk.Label(row,text='발굴 간격 (픽셀)').pack(side='left')
    spacing=tk.IntVar(value=32);ttk.Spinbox(row,from_=16,to=128,increment=16,textvariable=spacing,width=5).pack(side='left',padx=8)
    ttk.Button(row,text='지도 읽기 / 경로 준비',command=lambda:engine.commands.put(('prepare',max(16,min(128,spacing.get()))))).pack(side='left')
    ttk.Button(row,text='정지 (F10)',command=lambda:engine.commands.put(('pause',None))).pack(side='right')
    message=tk.StringVar(value='연결 중…');ttk.Label(frame,textvariable=message,wraplength=645).pack(fill='x',pady=9)
    metrics=tk.StringVar();ttk.Label(frame,textvariable=metrics).pack(anchor='w')
    canvas=tk.Canvas(frame,width=640,height=350,bg='#101820',highlightthickness=0);canvas.pack(fill='both',expand=True,pady=8)
    ttk.Label(frame,text='Ctrl+Alt+F8 시작/일시정지 · Ctrl+Alt+F9 3회 시범 · F10 긴급정지 · 다른 창 전환 시 자동 정지\n지도 변경 시 정지합니다. 현재 위치에서 걸어서 갈 수 있는 영역만 순회합니다.').pack(anchor='w')
    terrain=None;drawscale=1
    def poll():
        nonlocal terrain,drawscale
        while not events.empty():
            kind,value=events.get()
            if kind in ('message','error'):message.set(value)
            elif kind=='open_hunt_settings':show_hunt_editor(root,engine)
            elif kind=='mode':modes.current(1 if value=='drill' else 0)
            elif kind=='terrain':
                terrain,targets,pos=value;drawscale=min(640/terrain.width,340/terrain.height)
                canvas.delete('all')
                # Run-length rendering keeps the map preview lightweight.
                for y in range(terrain.height):
                    rowcells=terrain.cells[y*terrain.width:(y+1)*terrain.width];start=None
                    for x in range(terrain.width+1):
                        open_=x<terrain.width and rowcells[x]==0
                        if open_ and start is None:start=x
                        elif not open_ and start is not None:
                            canvas.create_rectangle(start*drawscale,y*drawscale,x*drawscale,(y+1)*drawscale,fill='#284956',outline='');start=None
                for x,y in targets[::max(1,len(targets)//1500)]:
                    canvas.create_rectangle(x*drawscale,y*drawscale,x*drawscale+1,y*drawscale+1,fill='#37b7b2',outline='')
            elif kind=='state':
                overlay.update(value)
                if 'position' not in value:continue
                if not value['running'] and value.get('last_stop'):message.set(value['last_stop']['message'])
                mode=f'크레이지 {value["crazy_remaining_ms"]/1000:.1f}초' if value['crazy_active'] else f'일반 게이지 {value["pressure"]:.1f}/200'
                metrics.set(f'순회 확인 {value["surveyed_sites"]:,}/{value["target_count"]:,}곳 · 보류 {value["skipped"]:,}곳 · 수집 {value["pickups"]} · {mode}')
                if value.get('mode')=='hunt':
                    h=value.get('health',{})
                    metrics.set(f'사냥 {value["hunt_kills"]}마리 · 수집 {value["pickups"]} · 몬스터 {value.get("hunt_visible_monsters",0)} · HP {h.get("hp","?")}/{h.get("max_hp","?")} · MP {h.get("mp","?")}/{h.get("max_mp","?")}')
                if terrain:
                    canvas.delete('hunt')
                    if value.get('mode')=='hunt':
                        points=[value['position']]+[m['position'] for m in value.get('hunt_route',[])]
                        if len(points)>1:canvas.create_line(*[v/16*drawscale for p in points for v in p],fill='#ed91cf',width=2,dash=(4,3),tags='hunt')
                        for m in value.get('hunt_route',[]):
                            hx,hy=(v/16*drawscale for v in m['position']);canvas.create_oval(hx-3,hy-3,hx+3,hy+3,fill='#f17879',outline='',tags='hunt')
                    canvas.delete('player');x,y=value['position'];x=x/16*drawscale;y=y/16*drawscale
                    canvas.create_oval(x-4,y-4,x+4,y+4,fill='#ffcc58',outline='white',tags='player')
        root.after(60,poll)
    def close():
        keymapper.close()
        engine.commands.put(('close',None));engine.closed=True
        # Allow the worker's finally block to release any held mouse button.
        root.after(150,root.destroy)
    root.protocol('WM_DELETE_WINDOW',close);worker.start();poll()
    if '--keys' in sys.argv:root.after(250,lambda:show_editor(root,keymapper))
    if '--hunt-settings' in sys.argv:root.after(250,lambda:show_hunt_editor(root,engine))
    try:root.mainloop()
    finally:keymapper.close();engine.closed=True;worker.join(timeout=2);k.CloseHandle(mutex)

def run():
    """Entry point: record start-up failures where the status file is read."""
    try:main()
    except Exception:LOG.write_text(json.dumps({'running':False,'error':traceback.format_exc()},ensure_ascii=False,indent=2),encoding='utf-8')
