from pathlib import Path
import ast
p=Path('outputs/trickster_helper.engine.py');s=p.read_text(encoding='utf-8');lines=s.splitlines(keepends=True)
names={'LootCollector','DropTracker','LootApproach','clear_of_players'}
nodes=[n for n in ast.parse(s).body if isinstance(n,(ast.ClassDef,ast.FunctionDef)) and n.name in names]
chunks={n.name:''.join(lines[n.lineno-1:n.end_lineno]) for n in nodes}
g=Path('outputs/trickster_helper.navigation.geometry.py');gs=g.read_text(encoding='utf-8');g.write_text(gs+'\n'+chunks['clear_of_players']+'\n',encoding='utf-8')
Path('outputs/trickster_helper.loot.py').write_text('"""Shared read-only loot tracking and ordinary-input approach policy."""\nimport math\nfrom trickster_helper.navigation.geometry import safe_point,clear_of_players\n\n'+'\n\n'.join(chunks[n] for n in ['LootCollector','DropTracker','LootApproach'])+'\n',encoding='utf-8')
for n in sorted(nodes,key=lambda n:n.lineno,reverse=True):del lines[n.lineno-1:n.end_lineno]
s=''.join(lines).replace('from trickster_helper.navigation.geometry import safe_point','from trickster_helper.navigation.geometry import safe_point,clear_of_players\nfrom trickster_helper.loot import LootCollector,DropTracker,LootApproach')
p.write_text(s,encoding='utf-8')
