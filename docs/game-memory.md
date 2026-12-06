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

## 의미 (드릴 phase)
`phase` 0 대기, 1 요청(드릴 지점으로 이동 중), 2–6 게이지, 7–8 마무리입니다. `actor_phase` 0은 정지, 1/2는 이동 중이고, 나머지는 공격·피격 같은 동작입니다. 해석 규칙은 [drill](drill.md)에 있습니다.

## 바꿀 때
`tests/test_memory_parsers.py`의 `FakeMemory`로 구조를 그대로 배치해서 기대 결과를 먼저 고정하세요. → [testing](testing.md)
