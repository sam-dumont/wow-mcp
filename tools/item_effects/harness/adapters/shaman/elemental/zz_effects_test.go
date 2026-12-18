package elemental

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
	cfg := zzeffects.FromSIML(proto.Class_ClassShaman, "../../../ui/specs/shaman/elemental/defaults.siml")
	zzeffects.References["SHAMAN/elemental"] = "spelldamage"
	zzeffects.Run(t, map[string]core.CharacterSuiteConfig{"SHAMAN/elemental": cfg})
}
