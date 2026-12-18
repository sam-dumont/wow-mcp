package feralcat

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
		Class: proto.Class_ClassDruid, Race: proto.Race_RaceNightElf,
		GearSet:     core.GetGearSet("../../../ui/specs/druid/feralcat/gear_sets", "cat"),
		Talents:     DefaultTalents,
		SpecOptions: core.SpecOptionsCombo{Label: "Standard", SpecOptions: DefaultSpecOptions},
		Rotation:    core.GetAplRotation("../../../ui/specs/druid/feralcat/apls", "adaptive"),
		Consumables: &proto.ConsumesSpec{},
	}
	zzeffects.References["DRUID/feral"] = "ap"
	zzeffects.Run(t, map[string]core.CharacterSuiteConfig{"DRUID/feral": cfg})
}
