// Package zzlevelweights is wow-forever-coach-mcp's (GPL-3.0): tools/level_weights/sim60.py copies it into a WoWSims
// Forever checkout, with a copy of each tools/item_effects adapter calling it, to ask the simulator's
// own stat-weights calculation (core.StatWeights: DPS with +N of each stat against the baseline, over
// the same for the reference stat) for each spec's preset at level 60. Not part of WoWSims.
package zzlevelweights

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	googleProto "google.golang.org/protobuf/proto"
)

// References maps a spec key to its reference stat; set by the adapters (zzeffects' names).
var References = map[string]string{}

var weigh = []proto.Stat{
	proto.Stat_StatStrength, proto.Stat_StatAgility, proto.Stat_StatStamina, proto.Stat_StatIntellect,
	proto.Stat_StatSpirit, proto.Stat_StatSpellDamage, proto.Stat_StatArcaneDamage, proto.Stat_StatFireDamage,
	proto.Stat_StatFrostDamage, proto.Stat_StatHolyDamage, proto.Stat_StatNatureDamage, proto.Stat_StatShadowDamage,
	proto.Stat_StatAttackPower, proto.Stat_StatRangedAttackPower, proto.Stat_StatHitRating, proto.Stat_StatCritRating,
	proto.Stat_StatHasteRating, proto.Stat_StatExpertiseRating, proto.Stat_StatMP5, proto.Stat_StatArmor,
}
var weighPseudo = []proto.PseudoStat{proto.PseudoStat_PseudoStatMainHandDps, proto.PseudoStat_PseudoStatOffHandDps,
	proto.PseudoStat_PseudoStatRangedDps}

func reference(name, ref string) proto.Stat {
	switch {
	case ref == "spelldamage" || ref == "dmgheal":
		return proto.Stat_StatSpellDamage
	case ref == "ap+rap" && !strings.HasSuffix(name, "/survival"):
		return proto.Stat_StatRangedAttackPower
	}
	return proto.Stat_StatAttackPower
}

// Run sims the spec named by $ZZ_LW_SPEC (each spec in its own process) and writes
// $ZZ_LW_OUT/<CLASS_spec>.json.
func Run(t *testing.T, specs map[string]core.CharacterSuiteConfig) {
	out, only := os.Getenv("ZZ_LW_OUT"), os.Getenv("ZZ_LW_SPEC")
	cfg, ok := specs[only]
	if out == "" || !ok {
		t.Skip("ZZ_LW_OUT unset or ZZ_LW_SPEC not in this package")
	}
	indiv := core.Ternary(cfg.IndividualBuffs != nil, cfg.IndividualBuffs, core.FullIndividualBuffs)
	raidBuffs := core.Ternary(cfg.RaidBuffs != nil, cfg.RaidBuffs, core.FullRaidBuffs)
	party := core.Ternary(cfg.PartyBuffs != nil, cfg.PartyBuffs, core.FullPartyBuffs)
	debuffs := core.Ternary(cfg.Debuffs != nil, cfg.Debuffs, core.FullDebuffs)
	player := core.WithSpec(&proto.Player{
		Class:              cfg.Class,
		Race:               cfg.Race,
		Equipment:          googleProto.Clone(cfg.GearSet.GearSet).(*proto.EquipmentSpec),
		Consumables:        cfg.Consumables,
		Buffs:              indiv,
		TalentsString:      cfg.Talents,
		Profession1:        core.Ternary(cfg.Profession1 != proto.Profession_ProfessionUnknown, cfg.Profession1, proto.Profession_Engineering),
		Profession2:        cfg.Profession2,
		Rotation:           cfg.Rotation.Rotation,
		Cooldowns:          cfg.Cooldowns,
		HealingModel:       cfg.HealingModel,
		InFrontOfTarget:    cfg.InFrontOfTarget,
		DistanceFromTarget: cfg.StartingDistance,
		ReactionTimeMs:     core.TernaryInt32(cfg.ReactionTimeMs != 0, cfg.ReactionTimeMs, 100),
		ChannelClipDelayMs: core.TernaryInt32(cfg.ChannelClipDelayMs != 0, cfg.ChannelClipDelayMs, 50),
	}, cfg.SpecOptions.SpecOptions)
	for len(player.Equipment.Items) < int(proto.ItemSlot_ItemSlotRanged)+1 {
		player.Equipment.Items = append(player.Equipment.Items, &proto.ItemSpec{})
	}
	var tanks []*proto.UnitReference
	if cfg.IsTank {
		tanks = append(tanks, &proto.UnitReference{Type: proto.UnitReference_Player, Index: 0})
	}
	// $ZZ_LW_NOHIT=1: the preset without its gear's hit rating (a bonus of minus the gear's), for a
	// preset whose gear caps hit, so the weight is hit's value below the cap.
	nohit := os.Getenv("ZZ_LW_NOHIT") == "1"
	gearHit := 0.0
	if nohit {
		cs := core.ComputeStats(&proto.ComputeStatsRequest{
			Raid: core.SinglePlayerRaidProto(player, party, raidBuffs, debuffs), SkipRotation: true})
		gearHit = cs.RaidStats.Parties[0].Players[0].GearStats.Stats[proto.Stat_StatHitRating]
		bonus := make([]float64, len(cs.RaidStats.Parties[0].Players[0].GearStats.Stats))
		bonus[proto.Stat_StatHitRating] = -gearHit
		player.BonusStats = &proto.UnitStats{Stats: bonus}
	}
	// $ZZ_LW_STATS=1: the preset's final stats (gear, talents, buffs) at 60, no stat weights: what a per
	// cent of the simulator's damage was a per cent of.
	if os.Getenv("ZZ_LW_STATS") == "1" {
		cs := core.ComputeStats(&proto.ComputeStatsRequest{
			Raid: core.SinglePlayerRaidProto(player, party, raidBuffs, debuffs), SkipRotation: true})
		data, _ := json.MarshalIndent(map[string]any{
			"spec": only, "final": cs.RaidStats.Parties[0].Players[0].FinalStats.Stats, "equipment": player.Equipment,
		}, "", " ")
		if err := os.WriteFile(filepath.Join(out, strings.ReplaceAll(only, "/", "_")+"_stats.json"), data, 0o644); err != nil {
			t.Fatal(err)
		}
		return
	}
	ref := reference(only, References[only])
	res := core.StatWeights(&proto.StatWeightsRequest{
		Player: player, PartyBuffs: party, RaidBuffs: raidBuffs, Debuffs: debuffs, Tanks: tanks,
		Encounter:          core.Ternary(cfg.Encounter.Encounter != nil, cfg.Encounter.Encounter, core.MakeSingleTargetEncounter(0)),
		SimOptions:         &proto.SimOptions{Iterations: 12500, RandomSeed: 101, IsTest: true},
		StatsToWeigh:       weigh,
		PseudoStatsToWeigh: weighPseudo,
		EpReferenceStat:    ref,
		HpsReferenceStat:   ref,
	})
	if res.GetError() != nil {
		t.Fatalf("%v", res.GetError())
	}
	w := res.GetDps()
	data, _ := json.MarshalIndent(map[string]any{
		"spec": only, "reference": ref.String(), "talents": cfg.Talents,
		"stats": w.GetEpValues().GetStats(), "pseudo": w.GetEpValues().GetPseudoStats(),
		"stats_stdev": w.GetEpValuesStdev().GetStats(), "pseudo_stdev": w.GetEpValuesStdev().GetPseudoStats(),
		"samples": res.GetSampleCounts().GetStats(), "pseudo_samples": res.GetSampleCounts().GetPseudoStats(),
		"equipment": cfg.GearSet.GearSet, "nohit": nohit, "gear_hit_rating": gearHit,
	}, "", " ")
	name := strings.ReplaceAll(only, "/", "_") + core.Ternary(nohit, "_nohit", "") + ".json"
	if err := os.WriteFile(filepath.Join(out, name), data, 0o644); err != nil {
		t.Fatal(err)
	}
}
