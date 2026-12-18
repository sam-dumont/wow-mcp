package hunter

// wow-forever-coach-mcp's (GPL-3.0): tools/item_effects copies this file into a WoWSims Forever checkout to hand
// the package's own test-suite setup to zzeffects. Not part of WoWSims.

import (
	"testing"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"github.com/wowsims/forever/sim/zzeffects"
)

var _ = proto.Class_ClassWarrior

// The hunter page's preset builds: Beast Mastery, Marksmanship, and melee Survival (the
// two-handed melee spec ForeverDB's Survival weights are for).
func TestZZEffects(t *testing.T) {
	dir := "../../ui/specs/hunter/dps/builds/"
	specs := map[string]core.CharacterSuiteConfig{
		"HUNTER/beastmastery": zzeffects.FromSIML(proto.Class_ClassHunter, dir+"bm.siml"),
		"HUNTER/marksmanship": zzeffects.FromSIML(proto.Class_ClassHunter, dir+"mm.siml"),
		"HUNTER/survival":     zzeffects.FromSIML(proto.Class_ClassHunter, dir+"sv_melee.siml"),
	}
	for k := range specs {
		zzeffects.References[k] = "ap+rap"
	}
	zzeffects.Run(t, specs)
}
