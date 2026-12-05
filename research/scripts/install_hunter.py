from pathlib import Path
p=Path('outputs/trickster_helper.hunt.hunter.py');s=p.read_text(encoding='utf-8');prefix=s.split('class Hunter:',1)[0]
prefix=prefix.replace('from trickster_helper.navigation.geometry import safe_point','from trickster_helper.navigation.geometry import safe_point,clear_of_players\nfrom trickster_helper.loot import LootCollector,DropTracker,LootApproach\nfrom trickster_helper.hunt.planner import HuntPlanner,identity\nfrom trickster_helper.hunt.skills import SkillBook,CastScheduler,load_settings,policy')
p.write_text(prefix+Path('work/new_hunter_body.py').read_text(encoding='utf-8'),encoding='utf-8')
