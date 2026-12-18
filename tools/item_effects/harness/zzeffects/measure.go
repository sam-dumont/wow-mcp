// Package zzeffects measures what an item's effect is worth to one spec in WoWSims Forever.
//
// This file is wow-forever-coach-mcp's (GPL-3.0), not WoWSims'. tools/item_effects/export.py copies it into a
// pinned WoWSims Forever checkout (MIT) as sim/zzeffects/, with one small test file per class
// package that hands it that package's own test-suite setup (gear set, talents, rotation,
// consumables, race, buffs). Nothing in the simulator is changed.
//
// For each job (spec, item, slot) it sims the spec's setup with the item in the slot, and with a
// twin of the item: the same database row under another id, without its proc and on-use
// entries. The simulator registers item effects by item id, so the twin carries the item's
// stats, weapon damage and speed but no effect. The gap is the effect's DPS; divided by the
// spec's DPS per point of attack power or spell damage (the simulator's own stat weights, same
// setup), it is the effect's worth in that stat.
package zzeffects

import (
	"encoding/json"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"sync"
	"testing"

	"github.com/wowsims/forever/assets/database"
	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"github.com/wowsims/forever/sim/core/stats"
	"github.com/wowsims/forever/sim/siml"
	"google.golang.org/protobuf/encoding/protojson"
	googleProto "google.golang.org/protobuf/proto"
)

// TwinOffset is added to an item id to make its twin's id.
const TwinOffset = 1_000_000_000

// Job is one item in one slot for one spec.
type Job struct {
	Spec string `json:"spec"`
	Item int32  `json:"item"`
	Slot string `json:"slot"` // mainhand, offhand, ranged or auto
}

// Input is what export.py writes to $ZZ_EFFECTS_IN.
type Input struct {
	Iterations int32   `json:"iterations"`
	Seed       int64   `json:"seed"`
	Probe      []int32 `json:"probe"` // items to report on (implemented or not), no sim
	Jobs       []Job   `json:"jobs"`
}

// Measured is one job's result.
type Measured struct {
	Job
	Slot      string  `json:"slot_used"`
	DPS       float64 `json:"dps"`
	DPSSE     float64 `json:"dps_se"`
	TwinDPS   float64 `json:"twin_dps"`
	TwinDPSSE float64 `json:"twin_dps_se"`
	Gap       float64 `json:"gap"`
	GapSE     float64 `json:"gap_se"`
	// Final stats the item gives and its twin does not, outside combat: a passive the simulator
	// registers by item id (non-zero only for such items).
	StaticDiff map[string]float64 `json:"static_diff,omitempty"`
	Error      string             `json:"error,omitempty"`
}

// SpecOut is one spec's file.
type SpecOut struct {
	Spec       string     `json:"spec"`
	Reference  string     `json:"reference"`
	PerPoint   float64    `json:"dps_per_point"`
	PerPointSE float64    `json:"dps_per_point_se"`
	BaseDPS    float64    `json:"base_dps"`
	Setup      any        `json:"setup"`
	Results    []Measured `json:"results"`
}

// Probed says whether the simulator implements an item's effect.
type Probed struct {
	Item        int32  `json:"item"`
	InDatabase  bool   `json:"in_database"`
	Registered  bool   `json:"registered"`
	Name        string `json:"name,omitempty"`
	HandType    string `json:"hand_type,omitempty"`
	ItemType    string `json:"item_type,omitempty"`
	ProcEntries int    `json:"proc_entries"`
	UseEntries  int    `json:"use_entries"`
}

var twinsOnce sync.Once

func addTwins() {
	var twins []*proto.SimItem
	for _, ui := range database.Load().Items {
		data, err := protojson.Marshal(ui)
		if err != nil {
			panic(err)
		}
		item := &proto.SimItem{}
		if err := (protojson.UnmarshalOptions{DiscardUnknown: true}).Unmarshal(data, item); err != nil {
			panic(err)
		}
		item.Id += TwinOffset
		item.Name += " (twin)"
		kept := item.ItemEffects[:0]
		for _, e := range item.ItemEffects {
			if e.GetProc() == nil && e.GetOnUse() == nil && e.StackingAura == nil {
				kept = append(kept, e)
			}
		}
		item.ItemEffects = kept
		twins = append(twins, item)
	}
	core.AddToDatabase(&proto.SimDatabase{Items: twins})
}

// Run reads $ZZ_EFFECTS_IN, sims the jobs whose spec is in specs and writes one JSON file per
// spec into $ZZ_EFFECTS_OUT (and probe.json when the input asks for probes).
func Run(t *testing.T, specs map[string]core.CharacterSuiteConfig) {
	in, out := os.Getenv("ZZ_EFFECTS_IN"), os.Getenv("ZZ_EFFECTS_OUT")
	if in == "" || out == "" {
		t.Skip("ZZ_EFFECTS_IN and ZZ_EFFECTS_OUT unset")
	}
	data, err := os.ReadFile(in)
	if err != nil {
		t.Fatal(err)
	}
	var input Input
	if err := json.Unmarshal(data, &input); err != nil {
		t.Fatal(err)
	}
	twinsOnce.Do(addTwins)
	if len(input.Probe) > 0 {
		writeJSON(t, filepath.Join(out, "probe.json"), probe(input.Probe))
	}
	names := make([]string, 0, len(specs))
	for name := range specs {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		var jobs []Job
		for _, j := range input.Jobs {
			if j.Spec == name {
				jobs = append(jobs, j)
			}
		}
		if len(jobs) == 0 {
			continue
		}
		res := runSpec(t, name, specs[name], jobs, input)
		writeJSON(t, filepath.Join(out, fileName(name)), res)
	}
}

func fileName(spec string) string {
	b := []byte(spec)
	for i, c := range b {
		if c == '/' {
			b[i] = '_'
		}
	}
	return string(b) + ".json"
}

func writeJSON(t *testing.T, path string, v any) {
	data, err := json.MarshalIndent(v, "", " ")
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, data, 0o644); err != nil {
		t.Fatal(err)
	}
}

func probe(ids []int32) []Probed {
	out := make([]Probed, 0, len(ids))
	for _, id := range ids {
		p := Probed{Item: id, Registered: core.HasItemEffect(id)}
		if item := core.GetItemByID(id); item != nil {
			p.InDatabase = true
			p.Name = item.Name
			p.HandType = item.HandType.String()
			p.ItemType = item.Type.String()
			for _, e := range item.ItemEffects {
				if e.GetProc() != nil {
					p.ProcEntries++
				}
				if e.GetOnUse() != nil {
					p.UseEntries++
				}
			}
		}
		out = append(out, p)
	}
	return out
}

// The suite's default setup with full buffs and its consumables, as its "FullBuffs" settings
// row and its AllItems rows sim it.
func baseline(cfg core.CharacterSuiteConfig) (*proto.Player, *proto.Raid, *proto.Encounter) {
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
	raid := core.SinglePlayerRaidProto(player, party, raidBuffs, debuffs)
	if cfg.IsTank {
		raid.Tanks = append(raid.Tanks, &proto.UnitReference{Type: proto.UnitReference_Player, Index: 0})
	}
	encounter := core.Ternary(cfg.Encounter.Encounter != nil, cfg.Encounter.Encounter, core.MakeSingleTargetEncounter(0))
	return player, raid, encounter
}

func options(input Input) *proto.SimOptions {
	return &proto.SimOptions{Iterations: input.Iterations, RandomSeed: input.Seed, UseLabeledRands: true}
}

// The stat an effect's DPS is turned into: attack power for physical damage dealers (a hunter's
// item attack power is both melee and ranged), spell damage for casters.
func referenceStats(reference string) []proto.Stat {
	switch reference {
	case "ap":
		return []proto.Stat{proto.Stat_StatAttackPower}
	case "ap+rap":
		return []proto.Stat{proto.Stat_StatAttackPower, proto.Stat_StatRangedAttackPower}
	case "spelldamage":
		return []proto.Stat{proto.Stat_StatSpellDamage}
	}
	panic("unknown reference " + reference)
}

func runSpec(t *testing.T, name string, cfg core.CharacterSuiteConfig, jobs []Job, input Input) SpecOut {
	reference := References[name]
	player, raid, encounter := baseline(cfg)

	base := core.RunRaidSim(&proto.RaidSimRequest{Raid: raid, Encounter: encounter, SimOptions: options(input)})
	if base.Error != nil {
		t.Fatalf("%s: baseline: %s", name, base.Error.Message)
	}

	refs := referenceStats(reference)
	sw := core.StatWeights(&proto.StatWeightsRequest{
		Player: googleProto.Clone(player).(*proto.Player), RaidBuffs: raid.Buffs, PartyBuffs: raid.Parties[0].Buffs,
		Debuffs: raid.Debuffs, Encounter: encounter, SimOptions: options(input), Tanks: raid.Tanks,
		StatsToWeigh: refs, EpReferenceStat: refs[0], HpsReferenceStat: refs[0],
	})
	if sw.Error != nil {
		t.Fatalf("%s: stat weights: %s", name, sw.Error.Message)
	}
	perPoint, varSum := 0.0, 0.0
	for _, s := range refs {
		perPoint += sw.Dps.Weights.Stats[s]
		sd := sw.Dps.WeightsStdev.Stats[s]
		varSum += sd * sd
	}

	results := make([]Measured, len(jobs))
	var wg sync.WaitGroup
	sem := make(chan struct{}, runtime.NumCPU())
	for i, job := range jobs {
		wg.Add(1)
		sem <- struct{}{}
		go func() {
			defer wg.Done()
			defer func() { <-sem }()
			results[i] = measure(player, raid, encounter, job, input)
		}()
	}
	wg.Wait()

	return SpecOut{
		Spec: name, Reference: reference, PerPoint: perPoint, PerPointSE: math.Sqrt(varSum),
		BaseDPS: base.RaidMetrics.Dps.Avg,
		Setup: map[string]any{
			"race": player.Race.String(), "talents": player.TalentsString,
			"gear": itemIDs(player.Equipment), "encounter_seconds": encounter.Duration,
			"targets": len(encounter.Targets), "target_level": encounter.Targets[0].Level,
			"iterations": input.Iterations, "seed": input.Seed, "labeled_rands": true,
			"buffs": "the suite's full raid, party and individual buffs and debuffs",
			"consumables": cfg.Consumables, "is_tank": cfg.IsTank,
		},
		Results: results,
	}
}

func itemIDs(e *proto.EquipmentSpec) []int32 {
	ids := make([]int32, len(e.Items))
	for i, it := range e.Items {
		ids[i] = it.GetId()
	}
	return ids
}

func slotFor(equipment *proto.EquipmentSpec, item *core.Item, slot string) (int, string) {
	switch slot {
	case "mainhand":
		return int(proto.ItemSlot_ItemSlotMainHand), ""
	case "offhand":
		// Only where the setup dual-wields: its off hand holds a weapon.
		oh := core.GetItemByID(equipment.Items[proto.ItemSlot_ItemSlotOffHand].GetId())
		if oh == nil || oh.Type != proto.ItemType_ItemTypeWeapon || oh.WeaponType == proto.WeaponType_WeaponTypeShield ||
			oh.WeaponType == proto.WeaponType_WeaponTypeOffHand {
			return -1, "the setup does not dual-wield"
		}
		return int(proto.ItemSlot_ItemSlotOffHand), ""
	case "ranged":
		return int(proto.ItemSlot_ItemSlotRanged), ""
	}
	eligible := core.EligibleSlotsForItem(item)
	if len(eligible) == 0 {
		return -1, "no slot"
	}
	for _, s := range eligible {
		if equipment.Items[s].GetId() == item.ID {
			return int(s), ""
		}
	}
	if eligible[0] == proto.ItemSlot_ItemSlotOffHand {
		mh := core.GetItemByID(equipment.Items[proto.ItemSlot_ItemSlotMainHand].GetId())
		if mh != nil && mh.HandType == proto.HandType_HandTypeTwoHand {
			return -1, "the setup wields a two-hander"
		}
	}
	return int(eligible[0]), ""
}

func withItem(player *proto.Player, raid *proto.Raid, slot int, id int32) *proto.Raid {
	r := googleProto.Clone(raid).(*proto.Raid)
	p := r.Parties[0].Players[0]
	worn := p.Equipment.Items[slot]
	spec := &proto.ItemSpec{Id: id}
	if worn.GetEnchant() != 0 {
		if item := core.GetItemByID(id); item != nil {
			if _, ok := core.FittingEnchantRow(worn.GetEnchant(), *item); ok {
				spec.Enchant = worn.GetEnchant()
			}
		}
	}
	p.Equipment.Items[slot] = spec
	if item := core.GetItemByID(id); item != nil && item.HandType == proto.HandType_HandTypeTwoHand && slot == int(proto.ItemSlot_ItemSlotMainHand) {
		p.Equipment.Items[proto.ItemSlot_ItemSlotOffHand] = &proto.ItemSpec{}
	}
	return r
}

func finalStats(raid *proto.Raid, encounter *proto.Encounter) []float64 {
	res := core.ComputeStats(&proto.ComputeStatsRequest{Raid: raid, Encounter: encounter})
	if res.ErrorResult != "" {
		return nil
	}
	return res.RaidStats.Parties[0].Players[0].FinalStats.Stats
}

func measure(player *proto.Player, raid *proto.Raid, encounter *proto.Encounter, job Job, input Input) Measured {
	m := Measured{Job: job}
	item := core.GetItemByID(job.Item)
	if item == nil {
		m.Error = "not in the simulator's database"
		return m
	}
	slot, why := slotFor(player.Equipment, item, job.Slot)
	if slot < 0 {
		m.Error = why
		return m
	}
	m.Slot = proto.ItemSlot(slot).String()
	with := withItem(player, raid, slot, job.Item)
	twin := withItem(player, raid, slot, job.Item+TwinOffset)

	if a, b := finalStats(with, encounter), finalStats(twin, encounter); a != nil && b != nil {
		for i := range a {
			if d := a[i] - b[i]; math.Abs(d) > 1e-6 {
				if m.StaticDiff == nil {
					m.StaticDiff = map[string]float64{}
				}
				m.StaticDiff[stats.Stat(i).StatName()] = d
			}
		}
	}

	r1 := core.RunRaidSim(&proto.RaidSimRequest{Raid: with, Encounter: encounter, SimOptions: options(input)})
	r2 := core.RunRaidSim(&proto.RaidSimRequest{Raid: twin, Encounter: encounter, SimOptions: options(input)})
	if r1.Error != nil || r2.Error != nil {
		m.Error = fmt.Sprintf("%v %v", r1.Error, r2.Error)
		return m
	}
	n := math.Sqrt(float64(input.Iterations))
	m.DPS, m.DPSSE = r1.RaidMetrics.Dps.Avg, r1.RaidMetrics.Dps.Stdev/n
	m.TwinDPS, m.TwinDPSSE = r2.RaidMetrics.Dps.Avg, r2.RaidMetrics.Dps.Stdev/n
	m.Gap = m.DPS - m.TwinDPS
	m.GapSE = math.Sqrt(m.DPSSE*m.DPSSE + m.TwinDPSSE*m.TwinDPSSE)
	return m
}

// References maps a spec key to its reference stat; set by the adapters.
var References = map[string]string{}

// FromSIML is a spec's setup read from one of the simulator's .siml presets, the way its priest
// and balance suites read their defaults.siml.
func FromSIML(class proto.Class, path string) core.CharacterSuiteConfig {
	f, err := siml.ReadFile(path)
	if err != nil {
		panic(err)
	}
	settings, player := f.Settings, f.Settings.GetPlayer()
	return core.CharacterSuiteConfig{
		Class:              class,
		Race:               player.GetRace(),
		Profession1:        player.GetProfession1(),
		Profession2:        player.GetProfession2(),
		GearSet:            core.GearSetCombo{Label: "default", GearSet: f.Equipment()},
		SpecOptions:        core.SpecOptionsCombo{Label: "default", SpecOptions: player.GetSpec()},
		Talents:            player.GetTalentsString(),
		Rotation:           core.RotationCombo{Label: "default", Rotation: f.Rotation()},
		Encounter:          core.EncounterCombo{Label: "default", Encounter: settings.GetEncounter()},
		StartingDistance:   player.GetDistanceFromTarget(),
		ReactionTimeMs:     player.GetReactionTimeMs(),
		ChannelClipDelayMs: player.GetChannelClipDelayMs(),
		Consumables:        player.GetConsumables(),
		IndividualBuffs:    player.GetBuffs(),
		PartyBuffs:         settings.GetPartyBuffs(),
		RaidBuffs:          settings.GetRaidBuffs(),
		Debuffs:            settings.GetDebuffs(),
		Cooldowns:          player.GetCooldowns(),
	}
}
