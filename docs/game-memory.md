# 게임 메모리

↑ [AGENTS](../AGENTS.md) · 관련: [architecture](architecture.md) · [testing](testing.md) · [hunt](hunt.md)

## 원칙
- 분석한 클라이언트 빌드 **하나**에만 맞춰져 있습니다. `win32/process.py`의 `ProcessReader`가 이미지 크기(`EXPECTED_IMAGE_SIZE`)와 탐지기 vtable로 빌드를 확인하고, 다르면 시작하지 않습니다.
- 모든 오프셋은 base 기준 RVA 또는 객체 기준 오프셋입니다. 값을 읽을 때마다 vtable, 범위, 개수를 검증하고, 맞지 않으면 `RuntimeError`/`ValueError`를 냅니다. 엔진은 이 예외를 "재시도 대기"로 처리합니다.
- 게임이 패치되면 오프셋을 다시 분석해야 합니다. 조사 도구와 덤프는 [research](../research/README.md)에 있습니다.

## 어디에 무엇이 있나
| 데이터 | 함수 | 핵심 위치 |
|---|---|---|
| 루트, 캐릭터, 월드 | `Game.state` | `base+0xCF2C60` → root, `root+0x568` → actor |
| 드릴 상태 | `Game.state` | `actor+0x67D4` (vtable `0x9CABFC`, phase `+0x24`, 압력 `+0x28`) |
| 드릴 모드 플래그 | `Game.state` | `actor+0x6790 & 0x0E` |
| 캐릭터 동작 phase | `Game.animation_state`, `game/player.py` `decode_player_phase` | `actor+0x4E8+index*16` |
| 충돌 격자 | `Game.terrain` | `world+0x18C4` 테이블, kind 1, 16px 타일 |
| 포탈 영역 | `Game.portal_regions` | `world+0x18D8` (`cTable<sRegion*>`) |
| 미니맵 표시 지점(NPC, 포탈) | `game/map_info.py` (`Game.map_info`, 조사 도구 `tools/inspect_minimap.py`) | `world+0x18EC` (`cTable<sSpot*>`, vtable RVA `0x9CB16C`). 레코드는 `id, kind, dest, x, y` int32입니다. kind 4 = NPC(미니맵 빨간 점과 상점 아이콘), kind 1 = 포탈 도착 지점(`dest` = 맵 번호), 2/7/9/13은 아직 모릅니다. 액터 테이블과 달리 먼 NPC도 들어 있습니다. 2026-12-06 아쿠아리스: 37개. 미니맵 표시와 대조해 13개가 맞았고, 라비다·돈 주반니 등 NPC 객체 좌표와는 정확히 같았습니다. |
| 액터 해시 테이블 | `game/actors.py` `scan_actor_table` | `root+0x38` (buckets, mask) |
| 몬스터, 아이템 | `monsters`, `Game.ground_items` | 위 테이블을 vtable/kind로 거름 |
| NPC, 펫, 다른 플레이어 | `Game.other_actors` (`other_characters`는 펫을 뺀 발 위치) | kind 3/9/11을 뺀 나머지 전부 |
| HP/MP, 퀵슬롯 | `game/player.py` | `actor+0x1C4`, `root+0x570 → +0x1BEC` |
| 스킬, 버프 | `game/skills.py` | `actor+0x6680`, `actor+0x404`. 스킬 이름은 스킬 정보 표에서 읽습니다. 한 번 읽은 이름은 기억해 두고, 끝내 못 읽으면 번호 대신 "이름을 읽지 못한 스킬"로 보여 줍니다. |
| 맵 이름 | `game/names.py` `map_name` | `base+0xC988F4` → 맵 번호 순서의 0x190바이트 배열. 칸의 `+4`는 맵 번호(일치해야 씀), `+0x14`는 이름(CP949, 0x40바이트). 2026-12-06 실측: 맵 804개, 4 = 고스트블루 입구, 27 = 고스트블루 필드1 - 북부 |
| 아이템 이름 | `game/names.py` `item_name` | 아이템 `+0x24` 템플릿의 `+0x14` 이름 포인터(CP949). 템플릿 `+0x0` 번호, `+0xC` 분류, `+0x50` 레벨. 번호→템플릿 해시 표는 `base+0xC97FE8+0x43E0`(스킬 표와 같은 구조, 2026-12-06 기준 44,077개) |
| 인벤토리 창, 칸, 아이템 레벨 | `game/inventory.py` `read_inventory` | `root+0x570 → +0x1BFC → +0x4C8` → [drill-swap](drill-swap.md) |
| 크레이지 보너스 | `Game.crazy_status` | `root+0x570 → +0x1C98` |

## 액터 종류 (`actor+0x3A`, RTTI 클래스로 확인)
1 Player/Avatar · 2 Npc1 · 3 Monster · 4 Pet · 9 아이템 · 11 스킬 이펙트(ESA*) · 14 SkillShopNpc. 처음 보는 kind는 NPC로 취급합니다(`PASSIVE_KINDS`). NPC의 클릭 영역(`bounds`, `+0x84`)은 발보다 훨씬 위에 있을 수도 있습니다. 새 맵이나 클래스를 조사할 때는 `tools/inspect_world.py`(관리자 권한, 읽기 전용)를 씁니다. 지형 레이어, 주변 액터의 클래스 이름, NPC 계열 RTTI를 `logs/world-inspect.json`에 기록합니다.

## 미니맵 (2026-12-06 조사)
- 창: UI 관리자 `+0x1C14` `MapUICtrl` → `+0x454` `uMapView`. `+0x58` int16 영역은 1024×768 기준 (882, 0, 142, 155)입니다.
- 미니맵은 맵 전체를 창에 늘려 그립니다. 가로 비율은 약 142 / 맵 너비(px)이고, 세로는 제목 줄(약 14px) 아래에 그립니다.
- NPC 객체(`Npc1` kind 2, `ShopNpc` 5, `SkillShopNpc` 14)는 이름이 `+0x3C`(CP949), 위치가 `+0x6C`에 있습니다. 맵을 옮겨도 메모리에 남고 위치만 (-1000, -1000)이 되므로, 지금 맵의 NPC 목록으로는 `sSpot`을 씁니다.
- **NPC 점의 이름** (2026-12-06 아쿠아리스에서 19개 확인):
  1. 맵 정보 표 `[base+0xC988F4] + map_index*0x190`에서 `+0x138` 배열 포인터, `+0x13C` 개수, `+0x140` 사인 파일 경로(`data\map\sign\sign_sq02.nri`)를 읽습니다. `+0x4`는 맵 번호입니다.
  2. 배열 레코드는 0xB4바이트이고 앞의 int32 두 개가 `(템플릿 번호, sSpot id)`입니다. 나머지는 대부분 0이고 `+0x18`이 -1입니다.
  3. 템플릿 → 이름은 `CharacterInfo` 노드(vtable RVA `0x9CC6D8`, 0x16C바이트)에서 읽습니다. `+0x10` = 1, `+0x14` 템플릿, `+0x18` 이름(CP949 0x20), `+0x38` 영문 이름. 링크 L은 노드 `+0xC`이고, `+0xC`에는 다음 노드의 L, `+0x4`에는 두 칸 앞 노드의 L이 있습니다.
     - 노드는 16개씩 블록으로 할당되고 `+0xC` 링크는 블록 안에서 끝납니다(마지막은 0). 블록끼리 잇는 구조는 찾지 못했습니다. `base+0xC98884` 객체의 해시 버킷은 다른 목록(`AutoDrillReqItemInfo`)의 것이었습니다.
     - 블록 첫 노드는 `+0`에 vtable이 없어서, 두 칸 뒤 노드의 `+0x4`로만 찾습니다.
     - 그래서 힙 전체에서 vtable을 찾아 노드를 모읍니다. 2026-12-06 실측 5,928개, 4.1초. 엔진은 게임마다 한 번 백그라운드 스레드에서 읽습니다(`Engine.load_character_names`).
  - 같은 NPC라도 맵마다 템플릿이 다를 수 있습니다(지아: NPC 객체 1038, 아쿠아리스 사인 17038).
  - 사인 파일에 없는 점도 있습니다. 아쿠아리스에서는 NPC 점 25개 중 6개(spot 3, 4, 8, 15, 22, 23)가 없었고, 4번은 미란다 워티, 22번은 콩지였습니다. 이런 점은 서버가 따로 내보내는 NPC로 보입니다. 이름은 화면에 나온 NPC 객체에서만 얻을 수 있습니다. `map_info.read`는 액터 테이블의 NPC(kind 2/5/14) 위치(`+0x6C`)가 점에서 24px 안이면 그 이름을 붙이고(`source: "seen"`), 같은 맵에 있는 동안 기억합니다. 객체 `+0x588` int16도 sSpot id로 보이지만(6개 중 5개 일치) 쓰지 않습니다.
- `phList<sNpcMarkInfo>`는 표시 종류 범례(`[상점]`, `[창고]` 등)이고, `phList<sPortalInfo>`는 레벨 구간표입니다. 둘 다 위치는 없습니다.

## 의미 (드릴 phase)
`phase` 0 대기, 1 요청(드릴 지점으로 이동 중), 2–6 게이지, 7–8 마무리입니다. `actor_phase` 0은 정지, 1/2는 이동 중이고, 나머지는 공격·피격 같은 동작입니다. 해석 규칙은 [drill](drill.md)에 있습니다.

## 바꿀 때
`tests/test_memory_parsers.py`의 `FakeMemory`로 구조를 그대로 배치해서 기대 결과를 먼저 고정하세요. → [testing](testing.md)
