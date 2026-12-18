package rogue

// wow-forever-coach-mcp's (GPL-3.0): tools/item_effects copies this file into a WoWSims Forever checkout to hand
// the package's own test-suite setup to zzeffects. Not part of WoWSims.

import (
	"testing"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"github.com/wowsims/forever/sim/zzeffects"
)

var _ = proto.Class_ClassWarrior

// The rogue page's preset builds (ui/specs/rogue/dps/presets.ts: Asn Muti, Combat SS, Subtlety
// Hemo talents with their gear sets) in the suite's setup (TestRogue).
func TestZZEffects(t *testing.T) {
	build := func(gear, talents string) core.CharacterSuiteConfig {
		return core.CharacterSuiteConfig{
			Class:       proto.Class_ClassRogue,
			Race:        proto.Race_RaceHuman,
			GearSet:     core.GetGearSet("../../ui/specs/rogue/dps/gear_sets", gear),
			Talents:     talents,
			Consumables: DefaultConsumables,
			SpecOptions: core.SpecOptionsCombo{Label: "Rogue", SpecOptions: DefaultOptions},
			Rotation:    core.GetAplRotation("../../ui/specs/rogue/dps/apls", "default"),
		}
	}
	specs := map[string]core.CharacterSuiteConfig{
		"ROGUE/assassination": build("muti", "00530311231251031-32030302020103-001"),
		"ROGUE/combat":        build("sinister", "00530320201-3200132202012321551"),
		"ROGUE/subtlety":      build("hemo", "00530301-320003-005233031321001151"),
	}
	for k := range specs {
		zzeffects.References[k] = "ap"
	}
	zzeffects.Run(t, specs)
}
