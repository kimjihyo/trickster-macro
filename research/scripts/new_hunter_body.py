class Hunter:
    def __init__(self,engine):
        self.e=engine;self.settings=load_settings();self.skill_catalog=[];self.skills=[];self.book=None;self.scheduler=CastScheduler()
        self.target=None;self.kills=0;self.inputs=0;self.next_input=0;self.next_scan=0;self.mobs=[];self.next_bar=0;self.next_potion={}
        self.blacklist={};self.no_damage_targets=0;self.trial_deadline=0;self.mode_retries=0;self.mode_next=0
        self.planner=None;self.planned_route=[];self.current_path=[];self.path_cost=0;self.path_at=0;self.target_since=0
        self.move_at=0;self.move_position=None;self.attack_started=None;self.damage_at=0;self.last_hp=None;self.last_damage=False
        self.before_drops=set();self.tracker=DropTracker();self.collector=None;self.collector_accounted=0;self.collect_at=0;self.loot_navigation=None
        self.finish_trial=False;self.empty_loot_until=0;self.last_ground_scan=0;self.ground=[];self.stage='준비';self.last_action=''
        self.loot_until=0;self.players=[];self.next_players=0;self.no_target_at=0;self.patrol=[];self.patrol_index=0
    def inspect_skills(self,state):
        self.page,self.slots=hotbar(self.e.game,state);self.bar_signature=signature(self.slots)
        self.book=SkillBook(self.e.game);self.skill_catalog=self.book.catalog(state,self.slots)
        self.settings=load_settings();self.skills=[policy(s,self.settings) for s in self.skill_catalog]
        self.e.events.put(('hunt_catalog',self.skill_catalog))
        return self.skill_catalog
    def prepare(self,state):
        self.inspect_skills(state);self.health=vitals(self.e.game,state);self.planner=HuntPlanner(self.e.terrain)
        self.target=None;self.scheduler=CastScheduler();self.next_bar=0;self.tracker=DropTracker();self.collector=None
        self.patrol=self.e.terrain.route(192,state['position']);self.patrol_index=0;self.no_target_at=0
        names=[f'F{s["slot"]} {s["name"]}' for s in self.skills if s['enabled']]
        self.e.notify('사냥 준비: 경로 거리로 목표 선택 / '+', '.join(names)+' / 공격·버프 설정에서 변경할 수 있습니다.')
    def reset(self):
        self.target=None;self.scheduler.attempt=None;self.next_input=time.monotonic()+.25;self.collector=None;self.mode_retries=0
        self.no_damage_targets=0;self.trial_deadline=time.monotonic()+180;self.finish_trial=False;self.attack_started=None
        self.next_scan=0;self.path_at=0;self.stage='목표 탐색'
    def report(self):
        return dict(hunt_kills=self.kills,hunt_inputs=self.inputs,hunt_target=self.target,health=getattr(self,'health',{}),
                    hunt_stage=self.stage,hunt_action=self.last_action,hunt_visible_monsters=len([m for m in self.mobs if living(m)]),
                    hunt_route=self.planned_route,hunt_path=self.current_path,hunt_path_cost=round(self.path_cost,1),
                    hunt_skills=[{k:s.get(k) for k in ('id','name','slot','role','enabled','interval','range')} for s in self.skills],
                    hunt_casts=self.scheduler.stats,hunt_planner_nodes=self.planner.visited if self.planner else 0)
    def key(self,key,now,delay=.12):
        self.e.mouse.tap_key(key);self.inputs+=1;self.next_input=now+delay
    def visible(self,point,state):
        x,y=point;cx,cy=state['camera'];rw,rh=state['render']
        return safe_point(x-cx,y-cy,rw,rh)
    def ground_items(self,state,now):
        if now>=self.last_ground_scan:
            self.ground=self.e.game.ground_items(state,radius=None);self.last_ground_scan=now+.06
        return self.ground
    def approach(self,point,state,now):
        e=self.e;px,py=state['position'];goal=self.planner.snap(point)
        if goal is None:return False
        path=e.terrain.path((px//16,py//16),goal);self.current_path=path
        self.path_cost=sum(22.4 if a[0]!=b[0] and a[1]!=b[1] else 16 for a,b in zip(path,path[1:]))
        candidate=None
        for x,y in path[1:]:
            p=(x*16+8,y*16+8);d=math.dist(p,(px,py))
            if d>320 or (d>96 and candidate is not None):break
            if self.visible(p,state) and clear_of_players(p,self.players):candidate=p
            if candidate and d>96:break
        if candidate is not None:
            e.mouse.click(candidate,state);self.inputs+=1;self.next_input=now+.32;self.stage='대상으로 이동';return True
        return False
    def abandon(self,now,reason):
        if self.target:self.blacklist[identity(self.target)]=now+20
        self.target=None;self.attack_started=None;self.scheduler.attempt=None;self.last_action=reason
    def refresh_target(self,state,now):
        if now>=self.next_scan:self.mobs=monsters(self.e.game,state);self.next_scan=now+.15
        if not self.target:return
        fresh=next((m for m in self.mobs if identity(m)==identity(self.target)),None)
        if fresh and fresh['hp']<=0:
            self.kills+=1;self.e.attempts=self.kills
            self.tracker.add(fresh['position'],self.before_drops,now)
            self.target=None;self.scheduler.attempt=None;self.attack_started=None
            self.collector=LootCollector(now);self.collector_accounted=0;self.collect_at=0;self.loot_navigation=None
            self.loot_until=now+2.8;self.finish_trial=bool(self.e.trial and self.kills-self.e.trial_start>=self.e.trial)
            self.stage='드롭 확인';self.e.notify(f'처치 확인 {self.kills}마리 — 수집 후 다음 대상');return
        if fresh is None or not living(fresh):self.abandon(now,'대상 이탈 / 재탐색');return
        self.last_damage=self.last_hp is not None and fresh['hp']<self.last_hp
        if self.last_damage:self.damage_at=now;self.no_damage_targets=0
        self.last_hp=fresh['hp'];self.target=fresh
    def collect(self,state,now):
        items=self.tracker.eligible(self.ground_items(state,now),now)
        if not self.collector and items:self.collector=LootCollector(now,quick=True);self.collector_accounted=0;self.loot_navigation=None
        if not self.collector:return False
        if now<self.collect_at:return True
        self.collect_at=now+.05;self.stage='자동 줍기'
        if items:
            target=min(items,key=lambda i:math.dist(i['position'],state['position']));key=identity(target)
            if not self.loot_navigation or self.loot_navigation[0]!=key:self.loot_navigation=(key,LootApproach(now))
            action,point=self.loot_navigation[1].step(now,state,target,self.e.terrain,self.players,close=self.collector.pulses>=3)
            if action!='ready':
                self.collector.deadline=max(self.collector.deadline,now+1.5)
                if action=='mode':self.key(0x44,now,.3)
                elif action=='move':self.e.mouse.click(point,state);self.inputs+=1;self.next_input=now+.3
                elif action=='blocked':self.e.pause('사냥 드롭에 안전하게 접근하지 못해 정지했습니다.')
                return True
        action=self.collector.step(now,items)
        self.e.pickups+=len(self.collector.picked)-self.collector_accounted;self.collector_accounted=len(self.collector.picked)
        if action=='key':self.key(0x5a,now,.12);self.e.pickup_keys+=1
        elif action=='blocked':self.e.pause('사냥 드롭이 남아 있어 정지했습니다. 가방·무게·줍기 권한을 확인하세요.')
        elif action=='done':
            self.collector=None;self.loot_until=0
            if self.finish_trial:self.e.pause('3마리 처치 및 자동 줍기 시범 완료. 오버레이에서 사냥 시작으로 계속합니다.')
        return True
    def handle_cast(self,state,now):
        a=self.scheduler.attempt
        if not a:return False
        skill=a['skill'];self.stage='스킬 시전 확인'
        if self.scheduler.finish(self.health,now,damage=self.last_damage and skill['role']=='attack'):
            self.next_input=now+.08;return True
        if not a['clicked'] and now>=a['click_at']:
            if skill['role']=='attack':
                if not self.target or identity(self.target)!=a['target'] or math.dist(self.target['position'],state['position'])>skill['range']:
                    self.key(0x1b,now);self.scheduler.attempt=None;return True
                point=(self.target['position'][0],self.target['position'][1]-12)
            else:point=state['position']
            if self.visible(point,state):self.e.mouse.click(point,state);self.inputs+=1;a['clicked']=True
            else:a['click_at']=now+.15
        return True
    def tick(self,state,now):
        e=self.e;self.last_damage=False
        if e.trial and self.trial_deadline and now>=self.trial_deadline:
            e.pause('3분 안에 시범 처치를 완료하지 못해 정지했습니다. 대상 및 스킬 설정을 확인하세요.');return
        self.health=vitals(e.game,state);h=self.health
        if h['hp']==0:e.pause('캐릭터 HP가 0이라 사냥을 정지했습니다.');return
        if now<self.next_input:return
        if now>=self.next_bar:
            page,slots=hotbar(e.game,state)
            if page!=self.page or signature(slots)!=self.bar_signature:
                e.pause('단축키 구성이 변경되었습니다. 사냥 설정에서 스킬 정보를 다시 읽어 주세요.');return
            self.slots=slots;self.next_bar=now+.6
        if now>=self.next_players:self.players=e.game.other_characters(state);self.next_players=now+.25
        self.refresh_target(state,now)
        if self.scheduler.attempt and self.handle_cast(state,now):return
        for stat,category in [('hp',10),('mp',11)]:
            threshold=self.settings[stat+'_percent']/100
            if h[stat]<h['max_'+stat]*threshold and now>=self.next_potion.get(stat,0):
                potion=next((s for s in self.slots if s.get('category')==category and s.get('count',0)>0),None)
                if potion:
                    self.key(potion['key'],now,.15);self.next_potion[stat]=now+1.2;self.last_action=stat.upper()+' 회복약';return
                if stat=='hp':e.pause('HP 회복약이 없어 사냥을 정지했습니다.');return
        if h['hp']<h['max_hp']*.20:e.pause('HP가 20% 미만이라 사냥을 정지했습니다.');return
        if state['drill_mode']:
            if state['phase']:return
            if state['actor_phase'] not in (0,1):return
            if now<self.mode_next:return
            if self.mode_retries>=3:e.pause('드릴 모드 해제를 확인하지 못했습니다.');return
            self.key(0x44,now,.2);self.mode_retries+=1;self.mode_next=now+.6;return
        if self.collect(state,now):return
        if self.target is None:
            self.target=self.planner.choose(state['position'],self.mobs,self.blacklist,now,self.settings['max_monster_hp'])
            self.planned_route=[{'actor':m['actor'],'id':m['id'],'position':m['position']} for m in self.planner.route]
            if self.target:
                self.current_path=self.planner.path;self.path_cost=self.planner.cost;self.target_since=now
                self.last_hp=self.target['hp'];self.damage_at=now;self.attack_started=None;self.move_position=state['position'];self.move_at=now
                self.before_drops={identity(i) for i in self.ground_items(state,now)}
                self.e.notify(f'경로 기준 대상 #{self.target["id"]} 선택 · 이동 {self.path_cost:.0f}px / 다음 {len(self.planned_route)}개 대상 계획')
            else:
                self.stage='탐색: 메모리에 유효한 몬스터 없음'
                if not self.no_target_at:self.no_target_at=now
                if now-self.no_target_at>60:e.pause('60초 동안 유효한 몬스터를 찾지 못했습니다. 맵과 대상 HP 제한을 확인하세요.');return
                if not self.patrol:return
                if self.patrol_index>=len(self.patrol):self.patrol_index=0
                cell=self.patrol[self.patrol_index];point=(cell[0]*16+8,cell[1]*16+8)
                if math.dist(point,state['position'])<=24 or not self.approach(point,state,now):self.patrol_index+=1
                return
        self.no_target_at=0
        point=self.target['position'];distance=math.dist(point,state['position']);click=(point[0],point[1]-12)
        if not self.visible(click,state) or distance>max([s['range'] for s in self.skills if s['enabled'] and s['role']=='attack'] or [64]):
            if math.dist(state['position'],self.move_position or state['position'])>8:self.move_position=state['position'];self.move_at=now
            if now-self.move_at>3 or (now-self.target_since>25 and self.attack_started is None):self.abandon(now,'추격 경로 정체');return
            if not self.approach(point,state,now):self.abandon(now,'안전한 접근 경로 없음')
            return
        # Buffs are prepared before spending attack MP. Their refresh interval is
        # configurable; it is not presented as a decoded in-game buff duration.
        buff=self.scheduler.choose(self.skills,h,now,distance,self.settings,buffs=True)
        if buff:
            self.key(0x6f+buff['slot'],now,.08);self.scheduler.begin(buff,h,None,now);self.last_action='버프: '+buff['name'];return
        if self.attack_started is not None and now-self.damage_at>12:
            self.no_damage_targets+=1;self.abandon(now,'12초 동안 피해 없음')
            if self.no_damage_targets>=3:e.pause('세 대상에서 피해를 확인하지 못했습니다. 공격 스킬과 대상 조건을 확인하세요.')
            return
        # Allow an active attack animation to finish; avoid repeatedly cancelling
        # multi-hit skills with basic-attack clicks.
        if state['actor_phase']==5 and self.attack_started is not None and now-self.attack_started<1.3:return
        attack=self.scheduler.choose(self.skills,h,now,distance,self.settings,buffs=False)
        if attack:
            self.key(0x6f+attack['slot'],now,.08);self.scheduler.begin(attack,h,identity(self.target),now)
            if self.attack_started is None:self.damage_at=now
            self.attack_started=now;self.last_action='공격: '+attack['name'];return
        if self.settings['basic_attack']:
            if distance>64:
                if not self.approach(point,state,now):self.abandon(now,'기본 공격 접근 실패')
                return
            e.mouse.click(click,state);self.inputs+=1;self.next_input=now+.6
            if self.attack_started is None:self.damage_at=now
            self.attack_started=now;self.stage='전투';self.last_action='기본 공격'
        elif not any(s['enabled'] and s['role']=='attack' for s in self.skills):e.pause('사용할 공격 스킬이나 기본 공격이 지정되지 않았습니다.')
