package priest

// wow-forever-coach-mcp's (GPL-3.0): tools/level_weights copies this file into a WoWSims Forever checkout to ask
// the simulator's own stat-weights calculation (core.StatWeights: DPS with +N of each stat against the
// baseline, over the same for the reference stat) for the Shadow page's preset at level 60. Not part
// of WoWSims.

import (
	"encoding/json"
	"os"
	"testing"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	googleProto "google.golang.org/protobuf/proto"
)

func TestZZLevelWeights(t *testing.T) {
	out := os.Getenv("ZZ_LEVEL_WEIGHTS_OUT")
	if out == "" {
		t.Skip("ZZ_LEVEL_WEIGHTS_OUT unset")
	}
	cfg := defaultBuild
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
		DistanceFromTarget: cfg.StartingDistance,
		ReactionTimeMs:     core.TernaryInt32(cfg.ReactionTimeMs != 0, cfg.ReactionTimeMs, 100),
		ChannelClipDelayMs: core.TernaryInt32(cfg.ChannelClipDelayMs != 0, cfg.ChannelClipDelayMs, 50),
	}, cfg.SpecOptions.SpecOptions)
	res := core.StatWeights(&proto.StatWeightsRequest{
		Player: player, PartyBuffs: party, RaidBuffs: raidBuffs, Debuffs: debuffs,
		Encounter:  core.Ternary(cfg.Encounter.Encounter != nil, cfg.Encounter.Encounter, core.MakeSingleTargetEncounter(0)),
		SimOptions: &proto.SimOptions{Iterations: 12500, RandomSeed: 101, IsTest: true},
		StatsToWeigh: []proto.Stat{proto.Stat_StatSpellDamage, proto.Stat_StatShadowDamage, proto.Stat_StatIntellect,
			proto.Stat_StatSpirit, proto.Stat_StatMP5, proto.Stat_StatStamina, proto.Stat_StatArmor},
		PseudoStatsToWeigh: []proto.PseudoStat{proto.PseudoStat_PseudoStatSpellCritPercent,
			proto.PseudoStat_PseudoStatSpellHitPercent, proto.PseudoStat_PseudoStatRangedDps},
		EpReferenceStat:  proto.Stat_StatSpellDamage,
		HpsReferenceStat: proto.Stat_StatSpellDamage,
	})
	if res.GetError() != nil {
		t.Fatal(res.GetError())
	}
	w := res.GetDps()
	data, _ := json.MarshalIndent(map[string]any{
		"stats": w.GetEpValues().GetStats(), "pseudo": w.GetEpValues().GetPseudoStats(),
		"stats_stdev": w.GetEpValuesStdev().GetStats(), "pseudo_stdev": w.GetEpValuesStdev().GetPseudoStats(),
		"dps_per_point": w.GetWeights().GetStats(), "dps_per_point_pseudo": w.GetWeights().GetPseudoStats(),
	}, "", " ")
	if err := os.WriteFile(out, data, 0o644); err != nil {
		t.Fatal(err)
	}
}
