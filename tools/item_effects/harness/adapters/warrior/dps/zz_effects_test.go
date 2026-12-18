package dps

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
	fury := dpsWarriorSuite()
	arms := fury
	arms.GearSet = core.GetGearSet("../../../ui/specs/warrior/dps/gear_sets", "p1_arms")
	arms.Talents = DefaultArmsTalents
	arms.Rotation = core.GetAplRotation("../../../ui/specs/warrior/dps/apls", "arms")
	zzeffects.References["WARRIOR/fury"] = "ap"
	zzeffects.References["WARRIOR/arms"] = "ap"
	zzeffects.Run(t, map[string]core.CharacterSuiteConfig{"WARRIOR/fury": fury, "WARRIOR/arms": arms})
}
