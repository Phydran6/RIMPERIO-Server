// ---------------------------------------------------------------------------
// Datei:        raid_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.12.12.00.00
//
// Beschreibung: Tests für die Auswertung der RAID-Werkzeuge (raid.go) mit
//               Ausgaben, wie sie auf echten Systemen vorkommen.
// ---------------------------------------------------------------------------

package core

import "testing"

func findArray(t *testing.T, arrays []RaidArray, name string) RaidArray {
	t.Helper()
	for _, a := range arrays {
		if a.Name == name {
			return a
		}
	}
	t.Fatalf("Verbund %q nicht gefunden in %+v", name, arrays)
	return RaidArray{}
}

func TestParseMdstat(t *testing.T) {
	text := `Personalities : [raid1] [raid6] [raid5] [raid4] [raid0]
md0 : active raid1 sdb1[1] sda1[0]
      1953382464 blocks super 1.2 [2/2] [UU]
      bitmap: 0/15 pages [0KB], 65536KB chunk

md1 : active raid5 sdd1[3] sdc1[1] sdb2[0](F)
      3906762752 blocks super 1.2 level 5, 512k chunk, algorithm 2 [3/2] [_UU]
      [=>...................]  recovery =  8.5% (166044672/1953381376) finish=150.2min speed=198264K/sec

md2 : active raid1 sde1[0]
      976630464 blocks super 1.2 [2/1] [U_]

md3 : inactive sdf1[0](S)
      976630464 blocks super 1.2

md4 : active raid1 sdg1[1] sdh1[0]
      976630464 blocks super 1.2 [2/2] [UU]
      [===>.................]  check = 17.0% (166044672/976630464) finish=50.2min speed=198264K/sec

unused devices: <none>
`
	arrays := ParseMdstat(text)
	if len(arrays) != 5 {
		t.Fatalf("5 Verbünde erwartet, %d erhalten", len(arrays))
	}
	if a := findArray(t, arrays, "md0"); a.State != "ok" || a.Level != "raid1" || len(a.Members) != 2 {
		t.Errorf("md0: %+v", a)
	}
	md1 := findArray(t, arrays, "md1")
	if md1.State != "rebuilding" || md1.Progress == nil || *md1.Progress != 8.5 {
		t.Errorf("md1 sollte im Wiederaufbau sein: %+v", md1)
	}
	failed := false
	for _, m := range md1.Members {
		if m.Name == "sdb2" && m.State == "failed" {
			failed = true
		}
	}
	if !failed {
		t.Errorf("md1: sdb2 sollte als fehlerhaft gelten: %+v", md1.Members)
	}
	if a := findArray(t, arrays, "md2"); a.State != "degraded" {
		t.Errorf("md2 sollte degraded sein: %+v", a)
	}
	if a := findArray(t, arrays, "md3"); a.State != "failed" {
		t.Errorf("md3 (inactive) sollte failed sein: %+v", a)
	}
	if a := findArray(t, arrays, "md4"); a.State != "checking" {
		t.Errorf("md4 (check) sollte checking sein: %+v", a)
	}
}

func TestParseZpoolStatus(t *testing.T) {
	text := `  pool: rpool
 state: DEGRADED
status: One or more devices could not be used because the label is missing or
	invalid.  Sufficient replicas exist for the pool to continue
	functioning in a degraded state.
action: Replace the device using 'zpool replace'.
  scan: scrub repaired 0B in 00:01:02 with 0 errors on Sun Dec  8 00:25:03 2026
config:

	NAME                                 STATE     READ WRITE CKSUM
	rpool                                DEGRADED     0     0     0
	  mirror-0                           DEGRADED     0     0     0
	    ata-Samsung_SSD_870-part3        ONLINE       0     0     0
	    ata-Samsung_SSD_860-part3        UNAVAIL      0     0     0  cannot open

errors: No known data errors

  pool: tank
 state: ONLINE
  scan: resilver in progress since Sat Dec 12 10:00:00 2026
	1.23T scanned at 512M/s, 800G issued at 300M/s, 2.00T total
	200G resilvered, 39.06% done, 01:10:00 to go
config:

	NAME        STATE     READ WRITE CKSUM
	tank        ONLINE       0     0     0
	  raidz2-0  ONLINE       0     0     0
	    sda     ONLINE       0     0     0
	    sdb     ONLINE       0     0     0
	    sdc     ONLINE       0     0     0  (resilvering)
	    sdd     ONLINE       0     0     2
	spares
	  sde       AVAIL

errors: No known data errors

  pool: backup
 state: ONLINE
config:

	NAME        STATE     READ WRITE CKSUM
	backup      ONLINE       0     0     0
	  sdx       ONLINE       0     0     0

errors: No known data errors
`
	arrays := ParseZpoolStatus(text)
	if len(arrays) != 3 {
		t.Fatalf("3 Pools erwartet, %d", len(arrays))
	}
	rpool := findArray(t, arrays, "rpool")
	if rpool.State != "degraded" || rpool.Level != "mirror" || len(rpool.Members) != 2 {
		t.Errorf("rpool: %+v", rpool)
	}
	if rpool.Members[1].State != "failed" {
		t.Errorf("rpool: zweite Platte sollte ausgefallen sein: %+v", rpool.Members)
	}
	tank := findArray(t, arrays, "tank")
	if tank.State != "rebuilding" || tank.Progress == nil || *tank.Progress != 39.06 || tank.Level != "raidz2" {
		t.Errorf("tank: %+v", tank)
	}
	spare := false
	for _, m := range tank.Members {
		if m.Name == "sde" && m.State == "spare" {
			spare = true
		}
		if m.Name == "sdd" && m.Note == "" {
			t.Errorf("tank: Prüfsummenfehler von sdd fehlen")
		}
	}
	if !spare {
		t.Errorf("tank: Ersatzplatte fehlt: %+v", tank.Members)
	}
	if b := findArray(t, arrays, "backup"); b.State != "ok" || b.Level != "einzeln" {
		t.Errorf("backup: %+v", b)
	}
}

func TestParseStorcli(t *testing.T) {
	text := `{
"Controllers":[
{
	"Command Status" : {"CLI Version" : "007.1017", "Controller" : 0, "Status" : "Success", "Description" : "None"},
	"Response Data" : {
		"Product Name" : "PERC H730P Mini",
		"Virtual Drives" : 2,
		"VD LIST" : [
			{"DG/VD" : "0/0", "TYPE" : "RAID1", "State" : "Dgrd", "Access" : "RW", "Size" : "558.375 GB", "Name" : "OS"},
			{"DG/VD" : "1/1", "TYPE" : "RAID5", "State" : "Optl", "Access" : "RW", "Size" : "3.637 TB", "Name" : ""}
		],
		"PD LIST" : [
			{"EID:Slt" : "32:0", "DID" : 0, "State" : "Onln", "DG" : 0, "Size" : "558.375 GB", "Model" : "ST600MM0208"},
			{"EID:Slt" : "32:1", "DID" : 1, "State" : "Rbld", "DG" : 0, "Size" : "558.375 GB", "Model" : "ST600MM0208"},
			{"EID:Slt" : "32:2", "DID" : 2, "State" : "Onln", "DG" : 1, "Size" : "1.818 TB", "Model" : "ST2000NM"},
			{"EID:Slt" : "32:3", "DID" : 3, "State" : "Onln", "DG" : 1, "Size" : "1.818 TB", "Model" : "ST2000NM"},
			{"EID:Slt" : "32:4", "DID" : 4, "State" : "Onln", "DG" : 1, "Size" : "1.818 TB", "Model" : "ST2000NM"},
			{"EID:Slt" : "32:5", "DID" : 5, "State" : "UBad", "DG" : "-", "Size" : "1.818 TB", "Model" : "ST2000NM"}
		]
	}
}
]
}`
	arrays, err := ParseStorcli(text, "perccli")
	if err != "" {
		t.Fatal(err)
	}
	if len(arrays) != 3 {
		t.Fatalf("3 Einträge erwartet (2 VD + defekte Platte), %d: %+v", len(arrays), arrays)
	}
	os := findArray(t, arrays, "c0/v0/0 OS")
	if os.State != "rebuilding" || os.Controller != "PERC H730P Mini" || len(os.Members) != 2 {
		t.Errorf("VD 0: %+v", os)
	}
	if a := findArray(t, arrays, "c0/v1/1"); a.State != "ok" || len(a.Members) != 3 {
		t.Errorf("VD 1: %+v", a)
	}
	if a := findArray(t, arrays, "c0 Platte 32:5"); a.State != "failed" {
		t.Errorf("UBad-Platte: %+v", a)
	}
	// Kein Controller: keine Verbünde, kein Fehler.
	none := `{"Controllers":[{"Command Status":{"Status":"Failure","Description":"No Controller found"}}]}`
	if a, err := ParseStorcli(none, "storcli"); err != "" || len(a) != 0 {
		t.Errorf("ohne Controller: %v %q", a, err)
	}
}

func TestParseSsacli(t *testing.T) {
	text := `
Smart Array P440ar in Slot 0 (Embedded)   (sn: PDNLH0BRH8B0NS)

   Port Name: 1I
   Port Name: 2I

   Array A (SAS, Unused Space: 0  MB)

      logicaldrive 1 (279.37 GB, RAID 1, Interim Recovery Mode)

      physicaldrive 1I:1:1 (port 1I:box 1:bay 1, SAS HDD, 300 GB, OK)
      physicaldrive 1I:1:2 (port 1I:box 1:bay 2, SAS HDD, 300 GB, Failed)

   Array B (SAS, Unused Space: 0  MB)

      logicaldrive 2 (838.1 GB, RAID 5, Recovering, 42% complete)

      physicaldrive 1I:1:3 (port 1I:box 1:bay 3, SAS HDD, 300 GB, OK)
      physicaldrive 1I:1:4 (port 1I:box 1:bay 4, SAS HDD, 300 GB, Rebuilding)
      physicaldrive 2I:1:5 (port 2I:box 1:bay 5, SAS HDD, 300 GB, OK)

   Array C (SAS, Unused Space: 0  MB)

      logicaldrive 3 (558.9 GB, RAID 1, OK)

      physicaldrive 2I:1:6 (port 2I:box 1:bay 6, SAS HDD, 600 GB, OK)
      physicaldrive 2I:1:7 (port 2I:box 1:bay 7, SAS HDD, 600 GB, OK)

   SEP (Vendor ID PMCSIERA, Model SRCv8x6G) 380  (WWID: 50014380355DE89F)
`
	arrays := ParseSsacli(text)
	if len(arrays) != 3 {
		t.Fatalf("3 logische Laufwerke erwartet, %d", len(arrays))
	}
	if a := findArray(t, arrays, "Slot 0 LD 1"); a.State != "degraded" || a.Level != "RAID 1" || len(a.Members) != 2 {
		t.Errorf("LD 1: %+v", a)
	}
	if a := findArray(t, arrays, "Slot 0 LD 2"); a.State != "rebuilding" || a.Progress == nil || *a.Progress != 42 {
		t.Errorf("LD 2: %+v", a)
	}
	if a := findArray(t, arrays, "Slot 0 LD 3"); a.State != "ok" || a.Controller != "Smart Array P440ar" {
		t.Errorf("LD 3: %+v", a)
	}
}

func TestParseArcconfMegacliOmreport(t *testing.T) {
	arc := `@@CONTROLLER 1
Controllers found: 1
----------------------------------------------------------------------
Logical device information
----------------------------------------------------------------------
Logical Device number 0
   Logical Device name                      : Mirror
   RAID level                               : 1
   Status of Logical Device                 : Degraded
   Size                                     : 952310 MB
Logical Device number 1
   Logical Device name                      : Data
   RAID level                               : 5
   Status of Logical Device                 : Optimal
`
	a := ParseArcconf(arc)
	if len(a) != 2 || a[0].State != "degraded" || a[1].State != "ok" || a[0].Name != "c1/ld0 Mirror" {
		t.Errorf("arcconf: %+v", a)
	}

	mega := `Adapter 0 -- Virtual Drive Information:
Virtual Drive: 0 (Target Id: 0)
Name                :
RAID Level          : Primary-1, Secondary-0, RAID Level Qualifier-0
Size                : 931.0 GB
State               : Degraded
Number Of Drives    : 2
`
	m := ParseMegacli(mega)
	if len(m) != 1 || m[0].State != "degraded" || m[0].Level != "RAID1" {
		t.Errorf("megacli: %+v", m)
	}

	om := `List of Virtual Disks in the System

Controller PERC H710 Mini (Embedded)
ID                                : 0
Status                            : Critical
Name                              : Virtual Disk 0
State                             : Degraded
Layout                            : RAID-1
Size                              : 278.88 GB (299439751168 bytes)

ID                                : 1
Status                            : Ok
Name                              : Data
State                             : Ready
Layout                            : RAID-5
`
	o := ParseOmreport(om)
	if len(o) != 2 || o[0].State != "degraded" || o[1].State != "ok" || o[0].Controller != "PERC H710 Mini (Embedded)" {
		t.Errorf("omreport: %+v", o)
	}
}

func TestParseDiskpartVolumes(t *testing.T) {
	en := `
Microsoft DiskPart version 10.0.17763.1

  Volume ###  Ltr  Label        Fs     Type        Size     Status     Info
  ----------  ---  -----------  -----  ----------  -------  ---------  --------
  Volume 0     D                       DVD-ROM         0 B  No Media
  Volume 1     C   System       NTFS   Mirror       931 GB  Failed Rd  Boot
  Volume 2     E   Data         NTFS   RAID-5      1862 GB  Healthy
  Volume 3         Recovery     NTFS   Partition    499 MB  Healthy    Hidden
  Volume 4     F   Spiegel2     NTFS   Mirror       100 GB  Rebuild

Leaving DiskPart...
`
	a := ParseDiskpartVolumes(en)
	if len(a) != 3 {
		t.Fatalf("3 RAID-Volumes erwartet, %d: %+v", len(a), a)
	}
	if a[0].State != "degraded" || a[0].Level != "Spiegel" || a[0].Name != "Volume 1 (C:) System" {
		t.Errorf("Volume 1: %+v", a[0])
	}
	if a[1].State != "ok" || a[1].Level != "RAID-5" {
		t.Errorf("Volume 2: %+v", a[1])
	}
	if a[2].State != "rebuilding" {
		t.Errorf("Volume 4: %+v", a[2])
	}
	de := `
  Volume ###  Bst  Bezeichnung  DS     Typ         Größe    Status     Info
  ----------  ---  -----------  -----  ----------  -------  ---------  --------
  Volume 1     C   System       NTFS   Spiegelung   931 GB  Fehlerfrei Startpar
  Volume 2     E   Daten        NTFS   Spiegelung   931 GB  Redundanz
`
	d := ParseDiskpartVolumes(de)
	if len(d) != 2 || d[0].State != "ok" || d[1].State != "degraded" {
		t.Errorf("deutsch: %+v", d)
	}
}

func TestParseStorageSpaces(t *testing.T) {
	text := `{"vdisks":[{"name":"Daten","resiliency":"Mirror","health":"Warning","op":["Degraded"],"size":2199023255552,"pool":"Pool1",
"disks":[{"name":"WDC WD20","serial":"WD-1","health":"Healthy","op":["OK"],"usage":"Auto-Select","size":2000398934016},
{"name":"WDC WD20","serial":"WD-2","health":"Unhealthy","op":["Lost Communication"],"usage":"Auto-Select","size":2000398934016}]},
{"name":"Archiv","resiliency":"Parity","health":"0","op":["2"],"size":1099511627776,"pool":"Pool1","disks":[]}],
"jobs":[],"controllers":["PERC H330 Adapter","Microsoft Storage Spaces Controller"],"dynamic":0,"spaces":true}`
	arrays, ctrls, dyn, err := ParseStorageSpaces(text)
	if err != nil {
		t.Fatal(err)
	}
	if len(arrays) != 2 || arrays[0].State != "degraded" || arrays[1].State != "ok" || dyn != 0 || len(ctrls) != 2 {
		t.Errorf("Speicherplätze: %+v %v", arrays, ctrls)
	}
	if arrays[0].Members[1].State != "failed" {
		t.Errorf("zweite Platte sollte ausgefallen sein: %+v", arrays[0].Members)
	}
	hint, known := raidControllerHint(ctrls[0])
	if !known || !coveredBy(hint, []string{"perccli"}) || coveredBy(hint, []string{"ssacli"}) {
		t.Errorf("Controller-Zuordnung PERC: %q %v", hint, known)
	}
	if _, known := raidControllerHint(ctrls[1]); known {
		t.Errorf("Storage-Spaces-Controller ist kein Hardware-RAID")
	}
}

func TestSplitSections(t *testing.T) {
	s := splitSections("@@SECTION storcli\n{\"a\":1}\n@@SECTION arcconf\n@@CONTROLLER 1\nx\n")
	if s["storcli"] != "{\"a\":1}" || s["arcconf"] != "@@CONTROLLER 1\nx\n" {
		t.Errorf("Abschnitte: %#v", s)
	}
}
