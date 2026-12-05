from pathlib import Path
p=Path('outputs/trickster_hunt.py');s=p.read_text(encoding='utf-8');prefix=s.split('class Hunter:',1)[0]
prefix=prefix.replace('from trickster_geometry import safe_point','from trickster_geometry import safe_point,clear_of_players\nfrom trickster_loot import LootCollector,DropTracker,LootApproach\nfrom trickster_hunt_planner import HuntPlanner,identity\nfrom trickster_hunt_skills import SkillBook,CastScheduler,load_settings,policy')
p.write_text(prefix+Path('work/new_hunter_body.py').read_text(encoding='utf-8'),encoding='utf-8')
