"""Input arbitration: preserve actions and follow paths without click spam."""
import math

class ActionGate:
    def __init__(self):self.until=0;self.minimum=0;self.busy_seen=False;self.idle_at=None
    def start(self,now,duration):
        self.minimum=now+.25;self.until=now+max(.4,duration)+.6;self.busy_seen=False;self.idle_at=None
    def blocked(self,now,phase):
        if now>=self.until:return False
        if phase not in (0,1,2):self.busy_seen=True;self.idle_at=None
        elif self.busy_seen:
            if self.idle_at is None:self.idle_at=now
            if now>=self.minimum and now-self.idle_at>=.15:self.until=now;return False
        return now<self.minimum or self.busy_seen

class MovementLatch:
    def __init__(self):self.point=None;self.sent=0;self.suppressed=0
    def should_send(self,point,position,now):
        if self.point and now-self.sent<.45 and math.dist(position,self.point)>24 and math.dist(point,self.point)<48:
            self.suppressed+=1;return False
        self.point=point;self.sent=now;return True

def line_clear(terrain,start,end):
    """Supercover grid walk, including both sides of diagonal corner crossings."""
    x,y=start;gx,gy=end;dx=gx-x;dy=gy-y;nx=abs(dx);ny=abs(dy)
    sx=1 if dx>0 else -1;sy=1 if dy>0 else -1;ix=iy=0
    if (x,y) not in terrain.reachable:return False
    while ix<nx or iy<ny:
        decision=(1+2*ix)*ny-(1+2*iy)*nx
        if decision==0:
            if (x+sx,y) not in terrain.reachable or (x,y+sy) not in terrain.reachable:return False
            x+=sx;y+=sy;ix+=1;iy+=1
        elif decision<0:x+=sx;ix+=1
        else:y+=sy;iy+=1
        if (x,y) not in terrain.reachable:return False
    return True
class AimPolicy:
    """Bounded body-point calibration, retaining points with observed responses."""
    def __init__(self):self.preferred={};self.trials={}
    def key(self,mob):return mob.get('template',mob.get('max_hp',0))
    def offset(self,mob):return self.preferred.get(self.key(mob),(32,48,16)[self.trials.get(self.key(mob),0)%3])
    def point(self,mob):return (mob['position'][0],mob['position'][1]-self.offset(mob))
    def result(self,mob,offset,success):
        key=self.key(mob)
        if success:self.preferred[key]=offset;self.trials[key]=0
        elif key not in self.preferred:self.trials[key]=self.trials.get(key,0)+1

class CursorIntercept:
    """Compensate one short input-frame delay in screen space, with a hard cap."""
    def __init__(self):self.previous=None;self.velocity=None
    def sample(self,point,camera,now):
        screen=(point[0]-camera[0],point[1]-camera[1]);previous=self.previous
        self.previous=(screen,now)
        if previous is None:return point
        dt=now-previous[1];delta=(screen[0]-previous[0][0],screen[1]-previous[0][1])
        if not .008<=dt<=.15 or math.hypot(*delta)>40:self.velocity=None;return point
        velocity=(delta[0]/dt,delta[1]/dt)
        if self.velocity is not None:velocity=tuple(.5*a+.5*b for a,b in zip(velocity,self.velocity))
        self.velocity=velocity;lead=(velocity[0]*.025,velocity[1]*.025)
        length=math.hypot(*lead)
        if length>12:lead=(lead[0]*12/length,lead[1]*12/length)
        return (point[0]+lead[0],point[1]+lead[1])

# Player::GetState at client VA 0x6c8cd0, including its walking/transform cases.
PLAYER_PHASES=(0,-1,5,6,3,4,10,9,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,2,29,30,31,-1,27,2,0,0,0,0,27,3)
def decode_player_phase(code,movement,transformed=False):
    if transformed:
        value={1:-1,4:3,7:9,26:2}.get(code,0)
    else:value=PLAYER_PHASES[code] if 0<=code<len(PLAYER_PHASES) else 0
    return (2 if movement==2 else 1) if value==-1 else value
