"""Validated read-only skill metadata and user-configurable cast policy."""
import json,math,struct,time
from pathlib import Path

from trickster_helper.paths import APP_DIR
SETTINGS=APP_DIR/'trickster_hunt_settings.json'
DEFAULTS={'basic_attack':True,'prefer_weak':True,'hp_percent':60,'mp_percent':30,'mp_reserve_percent':20,'max_monster_hp':0,'skills':{}}
KINDS={1:'passive',2:'attack',3:'buff'}
CAST_MODES=('auto','target','instant','ground','self')
AREA_SKILLS={2111,2109}
# Client category 2 includes targeted healing, not just offensive spells.
SKILL_KINDS={2005:'heal'}

def load_settings():
    settings=dict(DEFAULTS,skills={})
    if SETTINGS.exists():
        try:settings.update(json.loads(SETTINGS.read_text(encoding='utf-8')))
        except (OSError,ValueError):pass
    try:return validate_settings(settings)
    except (ValueError,TypeError,AttributeError):return validate_settings(DEFAULTS)

def validate_settings(settings):
    out=dict(DEFAULTS,skills={});out['basic_attack']=bool(settings.get('basic_attack',True))
    out['prefer_weak']=bool(settings.get('prefer_weak',True))
    for key in ('hp_percent','mp_percent','mp_reserve_percent'):
        value=float(settings.get(key,DEFAULTS[key]))
        if not math.isfinite(value) or not 0<=value<=100:raise ValueError('HP/MP 비율은 0~100입니다.')
        out[key]=value
    out['max_monster_hp']=max(0,int(settings.get('max_monster_hp',0)))
    for key,value in settings.get('skills',{}).items():
        role=value.get('role','auto')
        if role not in ('auto','attack','buff','passive','off'):raise ValueError('스킬 분류가 올바르지 않습니다.')
        interval=float(value.get('interval',120 if role=='buff' else 5))
        reach=float(value.get('range',80));animation=float(value.get('animation',1.2))
        if not math.isfinite(interval) or not .5<=interval<=3600:raise ValueError('스킬 간격은 0.5~3600초입니다.')
        if not math.isfinite(reach) or not 24<=reach<=500:raise ValueError('스킬 거리는 24~500픽셀입니다.')
        if not math.isfinite(animation) or not 0<=animation<=10:raise ValueError('동작 대기는 0~10초입니다.')
        cast=value.get('cast','auto')
        if cast not in CAST_MODES:raise ValueError('스킬 입력 방식이 올바르지 않습니다.')
        radius=float(value.get('radius',96));minimum=int(value.get('min_targets',1))
        if not math.isfinite(radius) or not 16<=radius<=500:raise ValueError('범위 반경은 16~500픽셀입니다.')
        if not 1<=minimum<=20:raise ValueError('최소 대상 수는 1~20입니다.')
        out['skills'][str(int(key))]={'cast':cast,'radius':radius,'min_targets':minimum,'enabled':bool(value.get('enabled',True)),'role':role,'interval':interval,'range':reach,'animation':animation,'target':value.get('target','self') if value.get('target') in ('self','instant') else 'self'}
    return out

def save_settings(settings):
    out=validate_settings(settings);tmp=SETTINGS.with_suffix('.tmp')
    tmp.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(SETTINGS);return out

class SkillBook:
    def __init__(self,game):self.game=game;self.cache={}
    def lookup(self,offset,key,field):
        game=self.game;table,mask=struct.unpack('<II',game.read(game.base+0xc97fe8+offset,8))
        if not table or mask>262143 or (mask+1)&mask:raise ValueError('스킬 메타데이터 테이블 검증 실패')
        node=game.pointer(table+(key&mask)*4);seen=set()
        while node and node not in seen and len(seen)<256:
            seen.add(node);_,rec,node=struct.unpack('<III',game.read(node,12))
            if rec and game.pointer(rec+field)==key:return rec+8
        return 0
    def text(self,ptr,size=2048):
        if not ptr:return ''
        return self.game.read(ptr,size).split(b'\0',1)[0].decode('cp949',errors='replace')
    def learned(self,actor):
        game=self.game;head=game.read(actor+0x6680,0x30)
        table=struct.unpack_from('<I',head)[0];capacity=struct.unpack_from('<I',head,0x1c)[0]
        if not table or not 0<capacity<=2048:raise ValueError('배운 스킬 목록 검증 실패')
        raw=game.read(table,capacity*20);out={}
        for index in range(capacity):
            ptr,key=struct.unpack_from('<II',raw,index*20)
            if not ptr or not key:continue
            try:
                skill=game.read(ptr,0x1c);actual=struct.unpack_from('<I',skill,8)[0]
                level=struct.unpack_from('<h',skill,0xc)[0];param=struct.unpack_from('<I',skill,0x18)[0]
                if actual==key and 0<level<=100 and param and game.pointer(param)==key:out[key]={'level':level,'param':param}
            except (OSError,struct.error):continue
        return out
    def metadata(self,key,param=None):
        if key in self.cache:return self.cache[key].copy()
        game=self.game;param=param or self.lookup(0x3ee0,key,0xb0)
        if not param:return {'id':key,'name':f'스킬 {key}','description':'','kind':'unknown','category':0}
        raw=game.read(param,0x78);actual,category,name=struct.unpack_from('<III',raw)
        if actual!=key:raise ValueError('스킬 ID 검증 실패')
        result={'id':key,'name':self.text(name,256),'description':self.text(struct.unpack_from('<I',raw,0x14)[0]),
                'category':category,'kind':SKILL_KINDS.get(key,KINDS.get(category,'unknown')),'target_mode':struct.unpack_from('<I',raw,0x48)[0],'metadata_source':'game_memory'}
        self.cache[key]=result;return result.copy()
    def catalog(self,state,slots):
        learned=self.learned(state['actor']);slot_map={s['skill']:s['slot'] for s in slots if s['skill']}
        out=[]
        for key in sorted(set(learned)|set(slot_map)):
            try:
                meta=self.metadata(key,learned.get(key,{}).get('param'));meta.update(level=learned.get(key,{}).get('level',0),slot=slot_map.get(key))
                out.append(meta)
            except (OSError,ValueError,struct.error):out.append({'id':key,'name':f'스킬 {key}','kind':'unknown','description':'읽기 검증 실패','level':0,'slot':slot_map.get(key)})
        return out

def policy(meta,settings):
    override=settings.get('skills',{}).get(str(meta['id']),{})
    actual_kind=SKILL_KINDS.get(meta['id'],meta['kind'])
    role=override.get('role','auto');kind=actual_kind if role=='auto' else role
    # Passive classification from the client is authoritative, even if a stale
    # saved profile previously called the same ID an attack skill.
    if meta['kind']=='passive':kind='passive'
    animation=override.get('animation',{1103:2.8,1104:1.8,1004:1.0}.get(meta['id'],1.2))
    # Without a configured minimum, retry after the action window. The scheduler
    # separately backs off casts that the game does not confirm.
    base_interval=max(.5,animation) if kind=='attack' else (120 if kind=='buff' else 5)
    auto_cast=('instant' if meta.get('target_mode')==0 else 'self') if kind=='buff' else {0:'instant',2:'target',3:'ground'}.get(meta.get('target_mode',2))
    cast=override.get('cast','auto')
    if cast=='auto':
        cast=override.get('target',auto_cast) if kind=='buff' else auto_cast
    enabled=override.get('enabled',actual_kind in ('attack','buff') and cast is not None)
    enabled=enabled and kind in ('attack','buff') and cast is not None and meta.get('slot') is not None and meta.get('level',0)>0
    reach=override.get('range',{2111:96,2109:160}.get(meta['id'],80))
    return dict(meta,kind=actual_kind,role=kind,enabled=enabled,interval=override.get('interval',base_interval),cast=cast,
                radius=override.get('radius',96),min_targets=override.get('min_targets',1),
                area=meta['id'] in AREA_SKILLS or (kind=='attack' and cast in ('instant','ground','self')),
                range=reach,
                animation=animation,
                target=override.get('target','instant' if meta.get('target_mode')==0 else 'self'))


def active_effect_skills(game,state):
    """Read the linked effect list used by uSkillEStateGridItem (0xb90315).

    Follow occupied entries only: array slots retained after removal are stale.
    A racing or invalid snapshot raises, so callers can withhold buff input.
    """
    actor=state['actor'];head=game.read(actor+0x404,0x2c)
    table=struct.unpack_from('<I',head)[0]
    count=struct.unpack_from('<I',head,8)[0]
    capacity=struct.unpack_from('<I',head,0x14)[0]
    index=struct.unpack_from('<i',head,0x24)[0]
    if not table or not 0<capacity<=4096 or count>min(capacity,256):
        raise ValueError('현재 효과 목록 검증 실패')
    seen=set();skills=set()
    while index!=-1:
        if not 0<=index<capacity or index in seen or len(seen)>=count:
            raise ValueError('현재 효과 연결 목록 검증 실패')
        seen.add(index);node=game.read(table+index*40,40)
        effect=struct.unpack_from('<I',node,0x14)[0]
        if not effect:raise ValueError('현재 효과 포인터 검증 실패')
        raw=game.read(effect,0x18a)
        vtable=struct.unpack_from('<I',raw)[0]
        if not 0<=vtable-game.base<0x1959000:raise ValueError('현재 효과 객체 검증 실패')
        skill=struct.unpack_from('<H',raw,0x188)[0]
        if skill:skills.add(skill)
        index=struct.unpack_from('<i',node,0x20)[0]
    if len(seen)!=count or game.read(actor+0x404,0x2c)!=head:
        raise ValueError('현재 효과 목록 변경 중')
    return skills

class CastScheduler:
    def __init__(self):self.next_use={};self.failures={};self.mp_cost={};self.attempt=None;self.stats={'accepted':0,'unconfirmed':0}
    def required_mp(self,skill,health,settings):
        reserve = health['max_mp'] * settings.get('mp_reserve_percent',20) / 100
        return reserve + self.mp_cost.get(skill['id'],1)
    def choose(self,skills,health,now,distance,settings,buffs=False,active_buffs=()):
        for skill in sorted(skills,key=lambda s:(s.get('slot') or float('inf'),s['id'])):
            if not skill['enabled'] or (skill['role']=='buff')!=buffs:continue
            if buffs and (active_buffs is None or skill['id'] in active_buffs):continue
            if skill['role'] not in ('attack','buff') or now<self.next_use.get(skill['id'],0):continue
            if skill['role']=='attack' and distance>skill['range']:continue
            if health['mp']<self.required_mp(skill,health,settings):continue
            return skill
        return None
    def begin(self,skill,health,target,now):
        self.attempt={'skill':skill.copy(),'mp':health['mp'],'target':target,'time':now,'clicked':skill.get('cast',skill.get('target') if skill['role']=='buff' else 'target')=='instant','click_at':now+.12,'click_time':now if skill.get('cast',skill.get('target') if skill['role']=='buff' else 'target')=='instant' else None}
        self.next_use[skill['id']]=now+skill['interval']
    def finish(self,health,now,damage=False):
        a=self.attempt
        if not a:return False
        accepted=health['mp']<a['mp'] or damage
        started=a.get('click_time')
        if started is None:started=a['time']
        if not accepted and now-started<1.2:return False
        key=a['skill']['id']
        if accepted:
            self.stats['accepted']+=1;self.failures[key]=0
            if health['mp']<a['mp']:self.mp_cost[key]=a['mp']-health['mp']
        else:
            self.stats['unconfirmed']+=1;self.failures[key]=self.failures.get(key,0)+1
            delay = 2 ** min(self.failures[key]-1,3)
            self.next_use[key] = now + (max(10,delay) if a['skill']['role'] == 'buff' else delay)
        self.attempt=None;return True
    def cancel(self,now):
        if not self.attempt:return
        self.next_use[self.attempt['skill']['id']]=now+.8
        self.stats['cancelled']=self.stats.get('cancelled',0)+1
        self.attempt=None
