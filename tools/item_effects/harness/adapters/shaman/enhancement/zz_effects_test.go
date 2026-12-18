package enhancement

// wow-forever-coach-mcp's (GPL-3.0): tools/item_effects copies this file into a WoWSims Forever checkout to hand
// the package's own test-suite setup to zzeffects. Not part of WoWSims.

import (
	"testing"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"github.com/wowsims/forever/sim/zzeffects"
)

var _ = proto.Class_ClassWarrior

func TestZZEffects(t *testing.T) {
	cfg := core.CharacterSuiteConfig{
		Class:       proto.Class_ClassShaman,
		Race:        proto.Race_RaceOrc,
		SpecOptions: core.SpecOptionsCombo{Label: "Windfury", SpecOptions: imbueOptions(proto.ShamanImbue_WindfuryWeapon)},
		GearSet:     defaultBuild.GearSet,
		Talents:     DefaultTalents,
		Consumables: defaultBuild.Consumables,
		Profession1: proto.Profession_Engineering,
		Profession2: proto.Profession_Leatherworking,
		Rotation:    defaultBuild.Rotation,
	}
	zzeffects.References["SHAMAN/enhancement"] = "ap"
	zzeffects.Run(t, map[string]core.CharacterSuiteConfig{"SHAMAN/enhancement": cfg})
}
