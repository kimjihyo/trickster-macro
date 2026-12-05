import json,math,sys
from pathlib import Path
base=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(base/"outputs"))
from trickster_helper.engine import Game,find_game
from trickster_helper.hunt.hunter import monsters,living,vitals
h,p=find_game()
g=Game(p)
try:
    s=g.state()
    here=s["position"]
    mobs=[m for m in monsters(g,s) if living(m)]
    drops=g.ground_items(s,radius=220)
    result={"map":s["map_index"],"position":here,"health":vitals(g,s),
            "players_near":sum(math.dist(here,q)<180 for q in g.other_characters(s)),
            "closest_monsters":sorted((round(math.dist(here,m["position"])),m["position"],m["hp"]) for m in mobs)[:3],
            "closest_drops":sorted((round(math.dist(here,i["position"])),i["position"]) for i in drops)[:4]}
    (base/"work"/"background-target-availability.json").write_text(json.dumps(result,indent=2),encoding="utf8")
finally:g.close()
