package warlock

// wow-forever-coach-mcp's (GPL-3.0): tools/item_effects copies this file into a WoWSims Forever checkout to hand
// the package's own test-suite setup to zzeffects. Not part of WoWSims.

import (
	"testing"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"github.com/wowsims/forever/sim/zzeffects"
)

var _ = proto.Class_ClassWarrior

// The suite's builds (runBuildSuite): Affliction SM/Ruin, Demonology Fire Brand, Destruction.
func TestZZEffects(t *testing.T) {
	build := func(file string) core.CharacterSuiteConfig {
		b := core.GetTestBuildFromJSON(proto.Class_ClassWarlock, "../../ui/specs/warlock/dps/builds", file, core.ItemFilter{}, nil, nil)
		return core.CharacterSuiteConfig{
			Class:            proto.Class_ClassWarlock,
			Race:             b.Race,
			SpecOptions:      core.SpecOptionsCombo{Label: file, SpecOptions: b.SpecOptions.SpecOptions},
			GearSet:          core.GetGearSet("../../ui/specs/warlock/dps/gear_sets", file),
			Talents:          b.Talents,
			Consumables:      b.Consumables,
			Profession1:      b.Profession1,
			Profession2:      b.Profession2,
			Rotation:         core.RotationCombo{Label: file, Rotation: b.Rotation.Rotation},
			StartingDistance: 20,
		}
	}
	specs := map[string]core.CharacterSuiteConfig{
		"WARLOCK/affliction": build("sm_ruin"), "WARLOCK/demonology": build("demo_fire_brand"),
		"WARLOCK/destruction": build("destro"),
	}
	for k := range specs {
		zzeffects.References[k] = "spelldamage"
	}
	zzeffects.Run(t, specs)
}
