package mage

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
	specs := map[string]core.CharacterSuiteConfig{
		"MAGE/arcane": arcaneSuite(), "MAGE/fire": fireSuite(), "MAGE/frost": frostSuite(),
	}
	for k := range specs {
		zzeffects.References[k] = "spelldamage"
	}
	zzeffects.Run(t, specs)
}
