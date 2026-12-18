package protection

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
	zzeffects.References["PALADIN/protection"] = "spelldamage"
	zzeffects.Run(t, map[string]core.CharacterSuiteConfig{"PALADIN/protection": protectionSuite()})
}
