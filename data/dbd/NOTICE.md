# Client table definitions

Adapted from WoWDBDefs' `definitions/` (https://github.com/wowdev/WoWDBDefs),
Copyright WoWDBDefs Contributors, CC BY-SA 4.0
(https://creativecommons.org/licenses/by-sa/4.0/). Trimmed by
`tools/model3d_dbd.py`: only the tables the 3D view and the item facts read, and in each only
the COLUMNS section and the definition blocks for Forever's 1.60 builds.
The spell visual decoder also uses the event, target and effect type values from WoWDBDefs’
meta/enums. The spell definitions and enum values were taken from commit
8308f39154b540e71e7e6e896be1ae28261f4e8c; the five ItemDamage tables from commit
decd0c3b266deda72ac694cb35e3009f184accb4. These files stay under CC BY-SA 4.0. See THIRD_PARTY.md.
