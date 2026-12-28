# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.06.40.00
# Beschreibung: RIMPERIO - Gesicherte Kontakte und Termine als vCard und iCalendar
# ==============================================================================
import gzip
import json
import unittest
from datetime import datetime, timezone

from app.mdm import portable

ITEM = portable.ITEM


def packed(name, rows, **more):
    return gzip.compress(json.dumps({"version": 1, name: rows, **more}).encode())


def ms(*parts):
    return int(datetime(*parts, tzinfo=timezone.utc).timestamp() * 1000)


def unfold(raw):
    return raw.decode("utf-8").replace("\r\n ", "").split("\r\n")


class Cards(unittest.TestCase):
    def card(self, *rows, **more):
        return unfold(portable.vcards(packed("contacts", [{"account": "", "rows": list(rows), **more}])))

    def test_everything_a_contact_has(self):
        out = self.card({"kind": ITEM + "name", "data1": "Dr. Oma Müller", "data2": "Oma", "data3": "Müller", "data4": "Dr."},
                        {"kind": ITEM + "phone_v2", "data1": "+49 170 1", "data2": "2"}, {"kind": ITEM + "phone_v2", "data1": "030 1", "data2": "0"},
                        {"kind": ITEM + "email_v2", "data1": "oma@example.com", "data2": "1"},
                        {"kind": ITEM + "postal-address_v2", "data4": "Weg 1; Hof", "data7": "Köln", "data9": "50667", "data2": "1"},
                        {"kind": ITEM + "organization", "data1": "Garten, Obst", "data4": "Chefin"},
                        {"kind": ITEM + "note", "data1": "Erste Zeile\nZweite"}, {"kind": ITEM + "contact_event", "data1": "1950-05-01", "data2": "3"},
                        groups=["Familie"], photo="/9j/" + "A" * 200)
        for line in ("N:Müller;Oma;;Dr.;", "FN:Dr. Oma Müller", "TEL;TYPE=CELL:+49 170 1", "TEL:030 1", "EMAIL;TYPE=HOME:oma@example.com",
                     "ADR;TYPE=HOME:;;Weg 1\\; Hof;Köln;;50667;", "ORG:Garten\\, Obst;", "TITLE:Chefin", "NOTE:Erste Zeile\\nZweite", "BDAY:1950-05-01",
                     "CATEGORIES:Familie", "PHOTO;ENCODING=b;TYPE=JPEG:/9j/" + "A" * 200):
            self.assertIn(line, out)

    def test_without_a_name(self):
        self.assertIn("FN:030 1", self.card({"kind": ITEM + "phone_v2", "data1": "030 1"}))
        self.assertIn("FN:Bäcker", self.card({"kind": ITEM + "organization", "data1": "Bäcker"}))
        self.assertIn("FN:Ohne Namen", self.card())

    def test_lines_are_short(self):
        raw = portable.vcards(packed("contacts", [{"rows": [{"kind": ITEM + "note", "data1": "ä" * 300}]}]))
        self.assertTrue(all(len(line) <= 75 for line in raw.split(b"\r\n")))
        self.assertIn("NOTE:" + "ä" * 300, unfold(raw))


class Calendars(unittest.TestCase):
    def calendar(self, *events, name="Familie"):
        rows = [{"calendar": 3, **e} for e in events] + [{"calendar": 4, "id": 99, "title": "Fremd", "start": 1}]
        out = unfold(portable.calendars(packed("calendars", [{"id": 3, "name": name}], events=rows))[0][1])
        self.assertNotIn("SUMMARY:Fremd", out)
        return out

    def test_single_events(self):
        out = self.calendar({"id": 1, "title": "Zahnarzt", "place": "Köln", "start": ms(2026, 7, 1, 8), "end": ms(2026, 7, 1, 9), "zone": "Europe/Berlin",
                             "alarms": [[30, 1], [-1, 0]]},
                            {"id": 2, "title": "Urlaub", "start": ms(2026, 8, 1), "end": ms(2026, 8, 15), "all_day": 1, "zone": "UTC"})
        for line in ("DTSTART:20260701T080000Z", "DTEND:20260701T090000Z", "SUMMARY:Zahnarzt", "LOCATION:Köln", "TRIGGER:-PT30M",
                     "DTSTART;VALUE=DATE:20260801", "DTEND;VALUE=DATE:20260815"):
            self.assertIn(line, out)
        self.assertEqual(out.count("BEGIN:VALARM"), 1)

    def test_series_keeps_its_zone(self):
        out = self.calendar({"id": 1, "title": "Chor", "start": ms(2026, 1, 7, 18), "duration": "P5400S", "zone": "Europe/Berlin", "rrule": "FREQ=WEEKLY",
                             "exdate": "20260114T180000Z"},
                            {"id": 2, "title": "Chor (später)", "start": ms(2026, 7, 8, 18), "end": ms(2026, 7, 8, 19), "zone": "Europe/Berlin", "original": 1,
                             "original_time": ms(2026, 7, 8, 17)})
        for line in ("DTSTART;TZID=Europe/Berlin:20260107T190000", "DURATION:PT5400S", "RRULE:FREQ=WEEKLY", "EXDATE:20260114T180000Z",
                     "RECURRENCE-ID;TZID=Europe/Berlin:20260708T190000", "DTSTART;TZID=Europe/Berlin:20260708T200000"):
            self.assertIn(line, out)
        self.assertEqual(len({line for line in out if line.startswith("UID:")}), 1)

    def test_names_fit_for_files(self):
        raw = packed("calendars", [{"id": i, "name": n} for i, n in enumerate(("Mia/Ben", "Mia_Ben", "", "../.."))])
        self.assertEqual([n for n, _ in portable.calendars(raw)], ["Mia_Ben", "Mia_Ben 2", "Kalender", "_"])

    def test_unknown_zone(self):
        out = self.calendar({"id": 1, "title": "x", "start": ms(2026, 1, 7, 18), "zone": "Mars/Olympus", "rrule": "FREQ=DAILY"})
        self.assertIn("DTSTART:20260107T180000Z", out)


if __name__ == "__main__":
    unittest.main()
