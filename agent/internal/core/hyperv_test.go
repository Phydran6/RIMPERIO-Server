// ---------------------------------------------------------------------------
// Datei:        hyperv_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.15.12.00.00
//
// Beschreibung: Tests der Hyper-V-Auswertung: Zustände, Takt-Signal,
//               Replikation, Prüfpunkte, Platten, Speicher (Volume/CSV mit
//               VM-Dateien), Cluster-Knoten und die Kodierung fürs Skript.
// ---------------------------------------------------------------------------

package core

import (
	"encoding/base64"
	"testing"
	"unicode/utf16"
)

const sampleHyperV = `WARNUNG: irgendwas
{"present":true,"name":"HV01","service":"Running","os":"Microsoft Windows Server 2022 Datacenter 10.0.20348",
 "vmpath":"D:\\Hyper-V","vhdpath":"D:\\Hyper-V\\Disks","cpus":32,"memtotal":137438953472,"memfree":34359738368,
 "cpu":12.5,"uptime":86400,"cluster":"HVCL","nodes":[{"name":"HV01","state":"Up"},{"name":"HV02","state":"Down"}],
 "csvs":[{"name":"Cluster Disk 1","state":"Online","owner":"HV01","path":"C:\\ClusterStorage\\Volume1","size":1000,"free":100}],
 "vms":[
  {"id":"b1","name":"dc01","node":"HV01","state":"Running","status":"Operating normally","cpu":3,"cpus":4,
   "mem":4294967296,"memdemand":3000000000,"memstartup":4294967296,"memmax":0,"dynamic":false,"uptime":3600.7,
   "heartbeat":"OkApplicationsUnknown","integration":"Up to date","generation":2,"version":"10.0","clustered":true,
   "autostart":"StartIfRunning",
   "repl":{"state":"Replicating","health":"Warning","mode":"Primary","primary":"HV01","replica":"HVDR","last":"2026-12-15T10:00:00Z"},
   "checkpoints":[{"name":"alt","created":"2026-11-01T08:00:00Z","kind":"Standard"},{"name":"neu","created":"2026-12-14T08:00:00Z","kind":"Production"}],
   "disks":[{"name":"SCSI 0:0","path":"C:\\ClusterStorage\\Volume1\\dc01\\dc01.vhdx","type":"Dynamic","size":100,"used":40,"parent":""}],
   "nets":[{"name":"Netzwerkkarte","switch":"LAN","mac":"00155D010203","ips":["10.0.0.10","fe80::1"],"status":"Ok"}]},
  {"id":"b2","name":"Alt-SQL","node":"HV01","state":"OffCritical","status":"","cpu":5,"cpus":2,"mem":0,
   "memdemand":0,"memstartup":2147483648,"memmax":8589934592,"dynamic":true,"uptime":0,"heartbeat":"",
   "checkpoints":[],"disks":[],"nets":[{"name":"x","ips":"10.0.0.11"}]}
 ],
 "volumes":[{"name":"C:\\","label":"","size":500,"free":250},{"name":"C:\\ClusterStorage\\Volume1\\","size":1000,"free":100},
            {"name":"D:\\","label":"Daten","size":2000,"free":1000}],
 "switches":[{"name":"LAN","type":"External","adapter":"Intel X710"}],
 "events":[{"time":"2026-12-15T09:00:00Z","level":2,"source":"Microsoft-Windows-Hyper-V-VMMS","id":19100,"message":"Fehler beim Sichern"}],
 "errors":[]}`

func TestParseHyperV(t *testing.T) {
	r, err := ParseHyperV(sampleHyperV)
	if err != nil {
		t.Fatal(err)
	}
	if r.Platform != "hyperv" || r.Name != "HV01" || r.Cluster != "HVCL" || r.Service != "running" {
		t.Fatalf("Kopf falsch: %+v", r)
	}
	if len(r.Nodes) != 2 || !r.Nodes[0].Local || r.Nodes[0].Mem != 137438953472-34359738368 || r.Nodes[0].CPU != 12.5 {
		t.Fatalf("Host-Knoten falsch: %+v", r.Nodes)
	}
	if r.Nodes[1].Name != "HV02" || r.Nodes[1].State != "offline" {
		t.Fatalf("Cluster-Knoten falsch: %+v", r.Nodes[1])
	}
	if len(r.Guests) != 2 || r.Guests[0].Name != "Alt-SQL" {
		t.Fatalf("Gäste nicht nach Namen sortiert: %+v", r.Guests)
	}
	sql, dc := r.Guests[0], r.Guests[1]
	if sql.State != "critical" || sql.CPU != 0 || sql.MaxMem != 8589934592 {
		t.Fatalf("Alt-SQL falsch: %+v", sql)
	}
	if len(sql.Nets) != 1 || len(sql.Nets[0].IPs) != 1 || sql.Nets[0].IPs[0] != "10.0.0.11" {
		t.Fatalf("einzelne IP als Text nicht gelesen: %+v", sql.Nets)
	}
	if dc.State != "running" || dc.Heartbeat != "ok" || dc.Uptime != 3600 || dc.MaxMem != 4294967296 || !dc.Clustered {
		t.Fatalf("dc01 falsch: %+v", dc)
	}
	if dc.Replication == nil || dc.Replication.Health != "warning" || dc.Replication.Replica != "HVDR" {
		t.Fatalf("Replikation falsch: %+v", dc.Replication)
	}
	if len(dc.Checkpoints) != 2 || dc.Checkpoints[0].Name != "neu" {
		t.Fatalf("Prüfpunkte nicht neueste zuerst: %+v", dc.Checkpoints)
	}
	if dc.Disk != 40 || dc.MaxDisk != 100 {
		t.Fatalf("Plattensumme falsch: %d/%d", dc.Disk, dc.MaxDisk)
	}
	// CSV einmal (nicht zusätzlich als Volume), C: und D: als Volume
	if len(r.Storages) != 3 {
		t.Fatalf("Speicher falsch: %+v", r.Storages)
	}
	csv := r.Storages[0]
	if csv.Type != "csv" || csv.State != "ok" || csv.Used != 900 || !csv.Shared || !csv.VMs {
		t.Fatalf("CSV falsch: %+v", csv)
	}
	for _, s := range r.Storages[1:] {
		switch s.Path {
		case `C:\`:
			if s.VMs {
				t.Fatalf("C: hat keine VM-Dateien: %+v", s)
			}
		case `D:\`:
			if !s.VMs || s.Name != "D: (Daten)" || s.Used != 1000 {
				t.Fatalf("D: falsch (VM-Pfad liegt dort): %+v", s)
			}
		default:
			t.Fatalf("unerwarteter Speicher %+v", s)
		}
	}
	if len(r.Switches) != 1 || len(r.Events) != 1 || r.Events[0].Level != "error" {
		t.Fatalf("Switches/Ereignisse falsch: %+v %+v", r.Switches, r.Events)
	}
}

func TestParseHyperVAbsentAndBroken(t *testing.T) {
	if _, err := ParseHyperV(`{"present":false,"name":"PC"}`); err != ErrNoHyperV {
		t.Fatalf("ohne Hyper-V: %v", err)
	}
	if _, err := ParseHyperV("kein json"); err == nil {
		t.Fatal("kaputte Ausgabe muss ein Fehler sein")
	}
	r, err := ParseHyperV(`{"present":true,"name":"HV","service":"Running","error":"Modul fehlt"}`)
	if err != nil || len(r.Errors) != 1 || len(r.Nodes) != 1 {
		t.Fatalf("Modul fehlt: %v %+v", err, r)
	}
}

func TestHyperVStates(t *testing.T) {
	cases := map[string]string{"Running": "running", "Off": "stopped", "Saved": "saved", "Paused": "paused",
		"RunningCritical": "critical", "SavedCritical": "critical", "Starting": "starting", "Stopping": "stopping",
		"Other": "unknown", "": "unknown"}
	for in, want := range cases {
		if got := HyperVState(in); got != want {
			t.Errorf("%q: %q, erwartet %q", in, got, want)
		}
	}
	beats := map[string]string{"OkApplicationsHealthy": "ok", "OkApplicationsUnknown": "ok",
		"OkApplicationsCritical": "error", "LostCommunication": "lost", "NoContact": "none", "": ""}
	for in, want := range beats {
		if got := HyperVHeartbeat(in); got != want {
			t.Errorf("Takt %q: %q, erwartet %q", in, got, want)
		}
	}
}

func TestEncodePowerShell(t *testing.T) {
	raw, err := base64.StdEncoding.DecodeString(encodePowerShell("Größe 'x'"))
	if err != nil || len(raw)%2 != 0 {
		t.Fatal(err)
	}
	u := make([]uint16, len(raw)/2)
	for i := range u {
		u[i] = uint16(raw[2*i]) | uint16(raw[2*i+1])<<8
	}
	if got := string(utf16.Decode(u)); got != "Größe 'x'" {
		t.Fatalf("zurück: %q", got)
	}
}
