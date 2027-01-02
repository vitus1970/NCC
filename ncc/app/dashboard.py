"""Server-rendered local web pages. No scripts, external fonts, or requests."""
from html import escape
from localtime import local_time, zone_name
from status import SCENARIOS

STYLE = """
:root{color-scheme:dark;--bg:#0e151d;--panel:#17222e;--edge:#293945;--ink:#eef3f6;--muted:#a2b3c2;--teal:#58dfb5;--warn:#ffd180;--red:#ff9292}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}main{max-width:1070px;margin:auto;padding:32px 24px 48px}header{display:flex;align-items:center;justify-content:space-between;gap:12px;padding-bottom:24px;border-bottom:1px solid var(--edge);margin-bottom:26px}.brand{display:flex;align-items:center;gap:13px}.mark{background:#45cba6;color:#10271f;border-radius:12px;width:48px;height:48px;display:grid;place-items:center;font-size:19px;font-weight:850;letter-spacing:-.08em}h1{font-size:clamp(20px,3vw,26px);margin:0;line-height:1.2;letter-spacing:-.035em}h2{font-size:19px;letter-spacing:-.02em;margin:0 0 12px}h3{font-size:15px;margin:0}p{margin:0 0 8px}small,.muted{color:var(--muted);font-size:13px}.badge{display:inline-flex;align-items:center;gap:6px;border-radius:999px;padding:5px 11px;background:#23333d;color:#d9e3eb;font-size:13px;font-weight:650;white-space:nowrap}.badge:before{content:'';width:8px;height:8px;background:currentColor;border-radius:50%}.ok{color:var(--teal)}.warn{color:var(--warn)}.bad{color:var(--red)}.hero{border:1px solid var(--edge);border-left:4px solid currentColor;background:#17242d;border-radius:12px;padding:20px;margin-bottom:24px}.hero h2{color:inherit;font-size:23px;margin-bottom:4px}.hero p{color:var(--ink)}.hero .muted{color:var(--muted)}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;margin-bottom:24px}.card{background:var(--panel);border:1px solid var(--edge);border-radius:12px;padding:20px;min-width:0}.between{display:flex;align-items:center;justify-content:space-between;gap:8px}.number{font-size:clamp(25px,4vw,36px);font-weight:690;letter-spacing:-.04em;margin:15px 0 3px}.bar{height:10px;border-radius:9px;overflow:hidden;background:#354550;margin:12px 0 5px}.bar span{display:block;height:100%;border-radius:9px;background:#45cba6}.bar .weak{background:#e8ae62}.detail{margin-top:16px;border-top:1px solid var(--edge);padding-top:12px}.kv{display:flex;gap:12px;align-items:baseline;justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--edge)}.kv:last-child{border:0}.kv span:first-child{color:var(--muted)}.kv span:last-child{text-align:right;overflow-wrap:anywhere}.actions{display:flex;gap:10px;flex-wrap:wrap;margin:15px 0 24px}.button,button{display:inline-block;text-decoration:none;background:#273a45;color:var(--ink);border:1px solid #3b515d;padding:9px 13px;border-radius:7px;cursor:pointer;font:inherit}.button:hover,button:hover{background:#344e5b}.button:focus-visible,button:focus-visible{outline:2px solid var(--teal);outline-offset:3px}.active{background:#183c34;border-color:#45cba6;color:var(--teal)}.tablewrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;padding:10px 8px;border-bottom:1px solid var(--edge);vertical-align:top}th{color:var(--muted)}td code{white-space:nowrap;color:#c4e7e2}footer{color:var(--muted);font-size:12px;margin-top:24px}a{color:var(--teal)}ul{padding-left:20px;margin-bottom:0}.demo-banner{color:var(--warn);padding:10px 14px;border:1px dashed #75684e;border-radius:8px;margin-bottom:16px}form{margin:0}input[type=password]{display:block;margin:6px 0 0;padding:10px;border:1px solid var(--edge);border-radius:7px;background:var(--bg);color:var(--ink);font:inherit;width:min(100%,360px)}.label{font-size:12px;letter-spacing:.045em;font-weight:700;color:var(--muted);text-transform:uppercase}.empty{color:var(--muted);margin:8px 0}.section{margin-bottom:24px}@media (max-width:680px){main{padding:20px 14px 30px}.grid{grid-template-columns:1fr}.card{padding:16px}.brand .mark{width:42px;height:42px}header{align-items:flex-start}.badge{font-size:12px;white-space:normal}.hero h2{font-size:20px}}
"""


def e(value) -> str:
    return escape(str(value if value is not None else "—"), quote=True)


def capacity(n) -> str:
    if n is None:
        return "—"
    for value, label in ((10**12, "TB"), (10**9, "GB"), (10**6, "MB"), (1000, "kB")):
        if n >= value:
            return f"{n/value:.2f}".replace(".", ",") + f" {label}"
    return f"{n} B"


def timestamp(value, *, seconds=False) -> str:
    if not value:
        return "Noch nicht gemessen"
    return local_time(value,seconds=seconds,iso=False)


def duration(value):
    if type(value) not in (int,float) or value<0:
        return "Nicht erfasst"
    return f"{value:.2f}".replace(".",",")+" s"


def flag(value: bool) -> str:
    return '<span class="ok">Erlaubt</span>' if value else '<span class="warn">Gesperrt</span>'


def kv(label, value, raw=False) -> str:
    return f'<div class="kv"><span>{e(label)}</span><span>{value if raw else e(value)}</span></div>'


STANDBY_OBSERVATIONS = {
    "standby_reported": ("Standby gemeldet", "ok"),
    "timer_not_applied": ("Kein Timer bestätigt", "warn"),
    "waiting": ("Standby noch nicht bestätigt", "warn"),
    "activity": ("Aktiv / Block-I/O beobachtet", "warn"),
    "active_after_target": ("Aktiv trotz ruhigem Block-I/O-Fenster", "warn"),
    "unknown": ("Nicht bestätigt", "warn"),
}


def block_io_details(io):
    state=io.get("state")
    extra='<h3 style="margin-top:16px">Passive Block-I/O-Diagnose</h3>'
    if state not in ("baseline","observed"):
        return extra + '<p class="muted">Kernel-Zähler nicht verfügbar oder veraltet.</p>'
    extra += kv("Messzeit",timestamp(io.get("sample_at")))
    extra += kv("Bezugszeit",timestamp(io.get("baseline_at")))
    extra += kv("Bezug","Seit bestätigtem Timer-Befehl" if io.get("scope")=="timer" else "Seit neuer Messbasis")
    if state=="baseline":
        return extra + '<p class="muted">Messbasis erfasst; noch kein Vergleichsintervall.</p>'
    extra += kv("Lesevorgänge / Datenmenge",f'{io["reads"]} / {capacity(io["read_bytes"])}')
    extra += kv("Schreibvorgänge / Datenmenge",f'{io["writes"]} / {capacity(io["written_bytes"])}')
    extra += kv("Flush- / Discard-Vorgänge",f'{io["flushes"]} / {io["discards"]}')
    extra += kv("Laufende I/O",io["in_flight"])
    extra += kv("Aktivität im letzten Messfenster","Ja" if io["interval_activity"] else "Keine beobachtet")
    extra += kv("Ohne beobachtete Block-I/O",f'{io["quiet_seconds"]//60} min')
    extra += '<p class="muted">Kernel-Zähler erfassen nicht alle ATA-/USB-Kommandos. Keine Aussage über die tatsächliche Spindeldrehzahl.</p>'
    return extra


STANDBY_TEST_LABELS={
    "disabled":"Deaktiviert",
    "waiting_health":"Wartet auf aktuelles, unauffälliges SMART",
    "waiting_power":"Wartet auf bestätigten aktiven Zustand",
    "waiting_io":"Wartet auf 30 min ohne beobachtete Block-I/O",
    "ready":"Voraussetzungen erfüllt; nächster passiver Prüfzyklus",
    "blocked":"ATA-Abfragen ausgesetzt; kein Test",
    "claim_error":"Testnummer nicht sicher speicherbar; kein Befehl",
    "consumed":"Testnummer bereits verbraucht; keine Wiederholung",
    "aborted_activity":"Abgebrochen: I/O oder Messung geändert",
    "attempting":"Einmaliger Befehl wird ausgeführt",
    "accepted":"Standby-Befehl angenommen; Zustand noch nicht bestätigt",
    "already_standby":"Standby bereits gemeldet; Befehl übersprungen",
    "unconfirmed":"Befehl nicht bestätigt; keine Wiederholung",
}


def standby_test_details(test):
    state=test.get("state","unknown")
    extra='<h3 style="margin-top:16px">Einmaliger Backup-Standby-Test</h3>'
    extra += kv("Testnummer",test.get("id",0))
    extra += kv("Teststatus",STANDBY_TEST_LABELS.get(state,"Nicht bestätigt"))
    if test.get("command_at"):
        extra += kv("Testzeit",timestamp(test["command_at"]))
    if state in ("accepted","already_standby") and not test.get("post_at"):
        extra += kv("Beobachtungsfenster",f'Mindestens {test.get("hold_minutes",720)} min ohne ATA-Abfrage')
        if test.get("hold_until"):
            extra += kv("ATA-Abfragesperre bis frühestens",timestamp(test["hold_until"],seconds=True))
        extra += '<p class="muted">Jetzt Laufwerk äußerlich prüfen. Nicht neu starten; ACK ist kein Nachweis der Spindeldrehzahl.</p>'
    if test.get("post_at"):
        labels={"standby":"Standby gemeldet","active_idle":"Aktiv / Idle","unknown":"Unbekannt","unsupported":"Nicht unterstützt"}
        extra += kv("Erste Energieprüfung nach Test",labels.get(test.get("post_power"),"Unbekannt"))
        extra += kv("Messzeit",timestamp(test["post_at"]))
    if test.get("detail"):
        extra += kv("Befehlsdiagnose",test["detail"])
    return extra


def scsi_details(scsi):
    extra='<h3 style="margin-top:16px">Passive SCSI-Diagnose</h3>'
    if scsi.get("state") not in ("baseline","observed"):
        return extra+'<p class="muted">Kernel-Zähler nicht verfügbar oder veraltet.</p>'
    extra += kv("Messzeit",timestamp(scsi.get("sample_at")))
    extra += kv("Bezugszeit",timestamp(scsi.get("baseline_at")))
    if scsi.get("state")=="observed":
        for key,label in (("requests","SCSI-Anforderungen"),("completed","Abgeschlossen"),("errors","Fehler")):
            extra += kv(label,scsi.get(key))
        events=scsi.get("events",[])
        if events:
            last=events[-1]
            extra += kv("Letzte beobachtete Änderung (bis)",timestamp(last.get("to_at"),seconds=True))
            extra += kv("Anforderungen / Abschlüsse / Fehler",f'{last["requests"]} / {last["completed"]} / {last["errors"]}')
            extra += kv("Zeitfenster",{"outside_ata":"Außerhalb bekannter NCC-Aufträge",
                                      "ata_window":"ATA-Befehlsfenster (inkl. paralleler Zugriffe)",
                                      "backup_overlap":"Zeitlich überlappend mit NCC-Sicherungs-/Wiederherstellungsauftrag (gemischt möglich)",
                                      "unclassified":"Nicht zuverlässig zuordenbar"}.get(last.get("scope"),"Nicht zugeordnet"))
    if scsi.get("interval_scope") in ("backup_overlap","unclassified"):
        extra += kv("Aktuelles Messfenster","NCC-Auftrag zeitlich überlappend" if scsi["interval_scope"]=="backup_overlap" else "Zuordnung unbestätigt")
    outside=scsi.get("outside_ata",{})
    state=outside.get("state")
    if state=="repeated":
        extra += '<p class="warn">Wiederholte SCSI-Anforderungen außerhalb bekannter NCC-Aufträge: mögliche Fremdzugriffe.</p>'
    elif state=="observed":
        extra += '<p class="warn">SCSI-Anforderungen außerhalb bekannter NCC-Aufträge beobachtet.</p>'
    elif state=="quiet":
        extra += kv("Außerhalb bekannter NCC-Aufträge","Keine Anforderungen in erfassten Vergleichsfenstern")
    else:
        extra += kv("Außerhalb bekannter NCC-Aufträge","Noch kein bestätigtes Vergleichsfenster")
    if state in ("repeated","observed"):
        extra += kv("Beobachtungsfenster (letzte 2 h)",outside.get("windows"))
        extra += kv("Letzte Beobachtung (bis)",timestamp(outside.get("last_at"),seconds=True))
        extra += '<p class="muted">Auch Dateisystem- oder Mount-/Kapazitätszugriffe sind möglich; kein Prozessnachweis.</p>'
    return extra+'<p class="muted">Summenzähler, einschließlich NCC-Kommandos. Zeitliche Überlappung ist kein Verursachernachweis; nicht alle USB-Kommandos sind sichtbar. Zeitfenster und Befehlsverlauf stehen in der Diagnose-JSON.</p>'

def command_details(role):
    extra='<h3 style="margin-top:16px">Aktive Festplattenabfragen</h3>'
    kind=role.get("next_ata_kind")
    label={"regular":"Nächste geplante ATA-/SMART-Abfrage (frühestens)",
           "possible_test":"Möglicher Standby-Test (frühestens)",
           "post_test":"Erste ATA-Abfrage nach Ruhephase (frühestens)"}.get(kind,"Nächste ATA-Abfrage")
    extra += kv(label,"Ausgesetzt" if kind=="blocked" else timestamp(role.get("next_ata_at"),seconds=True))
    if role.get("next_capacity_at"):
        extra += kv("Nächste Speicherplatzmessung (frühestens)",timestamp(role["next_capacity_at"],seconds=True))
    history=role.get("command_history",[])
    if history:
        last=history[-1]
        names={"full":"SMART + Energiezustand","power":"Energiezustand","timer":"Standby-Timer","standby_now":"Direkter Standby-Test"}
        extra += kv("Letzter ATA-Befehl",names.get(last.get("operation"),"Unbekannt"))
        extra += kv("Befehlsstart",timestamp(last.get("start_at"),seconds=True))
        extra += kv("Befehlsende",timestamp(last.get("end_at"),seconds=True))
    return extra

def space_card(role: dict, admin: bool) -> str:
    state = role["state"]
    css = "ok" if state == "detected" else "warn"
    title = role["name"]
    # Disk size is not filesystem free capacity. Null stays unknown.
    n, total = role["free_bytes"], role["total_bytes"]
    if n is None or total is None or total <= 0:
        space = '<div class="number">—</div><div class="muted">Freier Speicherplatz nicht gemessen</div>'
    else:
        used = max(0, min(100, 100 * (total - n) / total))
        used_bytes = role.get("used_bytes", total-n)
        reserved = role.get("reserved_bytes", 0)
        reserve_note = f'<div class="muted">{e(capacity(reserved))} reserviert</div>' if reserved else ""
        klass = "weak" if used >= 80 else ""
        space = (f'<div class="number">{e(capacity(n))}</div><div class="muted">Freier Speicherplatz</div>'
                 f'<div class="bar" role="progressbar" aria-label="Nicht verfügbarer Speicher inklusive Reserve" aria-valuenow="{used:.1f}" '
                 f'aria-valuemin="0" aria-valuemax="100"><span class="{klass}" style="width:{used:.2f}%"></span></div>'
                 f'<div class="between muted"><span>{e(capacity(used_bytes))} belegt</span><span>{e(capacity(total))} gesamt</span></div>'
                 f'<div class="muted">Messzeit: {e(timestamp(role["measured_at"]))}</div>{reserve_note}')
    level=role.get("smart_level","unknown")
    smart_tone="ok" if level=="ok" else "bad" if level=="critical" else "warn"
    extra = kv("Energiezustand",role["power"])
    if role.get("power_at"):
        extra += kv("Letzte Energiezustandsprüfung",timestamp(role["power_at"]))
    extra += kv("SMART",f'<span class="{smart_tone}">{e(role["smart"])}</span>',True)
    if "smart_at" in role:
        extra += kv("SMART-Messzeit",timestamp(role["smart_at"]))
    if role.get("smart_stale"):
        extra += '<p class="warn">SMART-Messwerte veraltet — letzte bekannte Werte.</p>'
    if role.get("smart_blocked"):
        extra += '<p class="warn">Weitere ATA-Abfragen bis zum Neustart ausgesetzt.</p>'
    values=role.get("smart_values",{})
    if values:
        for key,label,unit in (("temperature_c","Temperatur"," °C"),("power_on_hours","Betriebsstunden"," h"),
                               ("reallocated","Ersetzte Sektoren",""),("pending","Schwebende Sektoren",""),
                               ("uncorrectable","Nicht korrigierbare Sektoren","")):
            val=values.get(key)
            extra += kv(label,f"{val:,}".replace(",",".")+unit if val is not None else "Nicht gemessen")
    if "timer_state" in role:
        timer={"disabled":"Nicht durch NCC gesetzt","pending":"Wartet auf aktives, unauffälliges Laufwerk",
               "applied":"Befehl bestätigt (nicht rücklesbar)","error":"Nicht bestätigt",
               "unsupported":"Nicht unterstützt"}.get(role["timer_state"],"Unbekannt")
        extra += kv("Standby-Timer",timer)
        if role.get("timer_at"):
            extra += kv("Letzter Timer-Versuch",timestamp(role["timer_at"]))
        if role["timer_state"]=="pending" and level in ("critical","warning"):
            extra += '<p class="warn">Timer nicht gesetzt: SMART-Auffälligkeit.</p>'
    if "standby_observation" in role:
        label,tone=STANDBY_OBSERVATIONS.get(role["standby_observation"],STANDBY_OBSERVATIONS["unknown"])
        extra += kv("Letzte Standby-Beobachtung",f'<span class="{tone}">{e(label)}</span>',True)
        if role["standby_observation"]=="active_after_target":
            extra += '<p class="muted">Timerwirkung unbestätigt; Abfrage oder USB-Bridge können den Zustand beeinflussen.</p>' 
    if admin:
        if "next_ata_kind" in role or role.get("next_capacity_at"):
            extra += command_details(role)
        if "block_io" in role:
            extra += block_io_details(role["block_io"])
        if "scsi_io" in role:
            extra += scsi_details(role["scsi_io"])
        if role.get("role")=="backup" and "standby_test" in role:
            extra += standby_test_details(role["standby_test"])
        if role.get("smart_attempt_at"):
            extra += kv("Letzter SMART-Versuch",timestamp(role["smart_attempt_at"]))
        if "mount_state" in role:
            extra += kv("Einbindung", {"mounted":"SMB-Schreibmount bestätigt" if role.get("mount_writable") else "Nur-Lese-Mount bestätigt","disabled":"Deaktiviert","starting":"Prüfung läuft","error":"Fehler","unknown":"Nicht bestätigt","stopped":"Beendet"}.get(role["mount_state"],"Nicht bestätigt"))
        partition = role.get("partition")
        if partition:
            extra += kv("Gerät", "/dev/" + partition["name"]) + kv("UUID", partition["uuid"])
            extra += kv("Typ", "Direktes Dateisystem" if partition.get("device_type") == "disk" else "Partition")
            extra += kv("Bezeichnung", partition.get("label") or "—")
            extra += kv("Gerätegröße (roh)", capacity(partition["size_bytes"]))
            extra += kv("udev ID_ATA",{"disabled":"0 – ATA-Merkmal ausgeblendet",
                                      "enabled":"1 – ATA-Merkmal sichtbar"}.get(partition.get("udev_ata"),"Nicht bestätigt"))
            extra += kv("udev ID_ATA_SMART_ACCESS",{"none":"none – Zugriffshinweis",
                        "other":"Andere Vorgabe"}.get(partition.get("udev_smart_access"),"Nicht gesetzt / unbekannt"))
            if partition.get("udev_ata")=="disabled":
                extra += '<p class="muted">Nur Host-Metadaten; kein Nachweis für deaktiviertes Firmware-SMART oder unterbundene Hostzugriffe.</p>'
    return (f'<section class="card"><div class="between"><h3>{e(title)}</h3>'
            f'<span class="badge {css}">{e("Erkannt" if state=="detected" else "Nicht bestätigt")}</span></div>'
            f'<p class="muted">{e(role["message"])}</p>{space}<div class="detail">{extra}</div></section>')


def replacement_section(plan, state):
    if not plan:
        return ""
    assigned=plan.get("assigned",{})
    rows=""
    for role,label in (("source","Produktiv-HDD"),("backup","Backup-HDD")):
        d=assigned.get(role,{})
        rows+=kv(label,(str(d["name"])+" · "+capacity(d.get("size_bytes"))) if d.get("name") else "Nicht bestätigt")
    candidates=plan.get("candidates",[])
    table=""
    if candidates:
        def size_hint(value):
            return "Ja" if value is True else "Nein" if value is False else "Unbekannt"
        for c in candidates:
            hint=c.get("raw_size_at_least_previous",{})
            table+=f'<tr><td>{e(c["name"])}<br>{e(c.get("model") or "—")}<br><code>{e(c.get("uuid") or "—")}</code></td><td>{e(capacity(c.get("size_bytes")))}</td><td>{e(c["message"])}</td><td>{e(size_hint(hint.get("source")))} / {e(size_hint(hint.get("backup")))}</td></tr>'
        table='<div class="tablewrap"><table><thead><tr><th>Unzugeordnetes USB-Gerät</th><th>Rohgröße</th><th>Metadatenprüfung</th><th>Rohgröße ≥ bisher (Prod. / Backup)</th></tr></thead><tbody>'+table+'</tbody></table></div>'
    else:
        table='<p class="muted">Keine unzugeordneten USB-Dateisystemgeräte erkannt.</p>'
    last=state.get("backup_last_result",{})
    content_check=("Letzter regulärer Sicherungsstand enthält Dateien; Datenprüfung und Platzbedarf für Migration bleiben erforderlich."
                   if last.get("files",0)>0 else "Noch keine bestätigte Sicherung echter Nutzdateien; kein Austausch freigegeben.")
    return f'''<section class="card section"><h2>Festplattenaustausch vorbereiten</h2>
      <p class="warn">Nur Planung: keine Änderung von UUIDs, Mounts oder Daten und keine automatische Formatierung.</p>
      {rows}{table}<p class="muted">Rohgrößenvergleich ist keine Platz-, SMART- oder Schreibfreigabe.</p>
      <p>{e(content_check)}</p>
      <p class="muted">Vor späterer Migration: alten Sicherungsstand unabhängig prüfen, Zielfestplatte eindeutig identifizieren,
       tatsächlich verfügbaren Speicher und SMART prüfen, Dienste stoppen und erst nach vollständiger Prüfung umschalten.
       Alte Sicherungsstände und ursprüngliche Quell-UUID erhalten. Keine HDD während eines Auftrags entfernen.</p></section>'''
 
def render(state: dict, admin: bool, *, control_token=None, requested=False) -> bytes:
    mode = state["mode"]
    tone = "ok" if mode == "read_write" else "bad" if mode == "offline" else "warn"
    badge = {"read_write": "Online", "read_only": "Schreibgeschützt", "offline": "Gesperrt",
             "recovering": "Wiederherstellung", "diagnostic": "Diagnosemodus", "mount_test": "Nur-Lese-Test", "backup_test": "Sicherungstest"}.get(mode, "Unbekannt")
    subtitle = "Administration · Diagnose" if admin else "Benutzerstatus"
    if state["demo"]:
        scenarios = "".join(f'<a class="button {"active" if key==state["scenario"] else ""}" href="?scenario={key}">{e(label)}</a>'
                            for key, label in SCENARIOS.items())
        demo = ('<div class="demo-banner"><strong>Simulation:</strong> Alle Daten und Schreibfreigaben sind fiktiv; '
                'keine echten Dateidienste aktiv.</div><nav class="actions" aria-label="Testszenarien">'+scenarios+'</nav>')
    else:
        demo = ""
    cards = "".join(space_card(role, admin) for role in state["roles"])
    access = (kv("Lesezugriff",flag(state["reads"]),True)+kv("Schreibzugriff",flag(state["writes"]),True)+
              kv("Datensicherung",state["backup_status"])+kv("Letzte erfolgreiche Sicherung",
                  timestamp(state["last_backup"]) if state["last_backup"] else "Keine"))
    if not state["demo"]:
        if state.get("smb_enabled"):
            access+=kv("SMB3",state.get("smb_message","Nicht bestätigt"))
            if state.get("smb_development"):
                access+=('<p class="warn">ENTWICKLUNG: SMART-Ausnahme nur für diese Produktiv-UUID. '
                         'Keine wichtigen Daten ablegen. Sicherung zeitversetzt, kein RAID1.</p>')
            if admin:
                access+=kv("Freigabe / Benutzer","NCC / nccshare")
                access+=kv("Netzwerkport","1445 (in HA zugewiesener Host-Port)")
        last=state.get("backup_last_result",{})
        if last:
            access+=kv("Letzte Nutzdatensicherung: Dateien",last.get("files","—"))
            access+=kv("Letzte Nutzdatensicherung: Umfang",capacity(last.get("bytes")))
            access+=kv("Letzte Nutzdatensicherung: Dauer",duration(last.get("duration_seconds")))
        fixture=state.get("fixture_last_result",{})
        if fixture.get("at"):
            access+=kv("Letzter Testdatei-Lauf",timestamp(fixture["at"]))
            access+=kv("Testdatei-Lauf: geprüfte Dateien",fixture.get("verified_files","—"))
            access+=kv("Testdatei-Lauf: Umfang beider Generationen",capacity(fixture.get("bytes")))
            access+=kv("Testdatei-Lauf: Dauer",duration(fixture.get("duration_seconds")))
            if all(fixture.get(k) is True for k in ("unchanged_linked","deleted_retained","changed_retained")):
                access+=kv("Versionierungstest","Hardlinks, Änderungen und gelöschte Dateien geprüft")
        restore=state.get("restore_last_result",{})
        if restore.get("at"):
            access+=kv("Letzter Wiederherstellungstest",timestamp(restore["at"]))
            access+=kv("Wiederhergestellte geprüfte Dateien",restore.get("verified_files","—"))
            access+=kv("Wiederhergestellter Umfang",capacity(restore.get("bytes")))
            access+=kv("Wiederherstellungstest: Dauer",duration(restore.get("duration_seconds")))
            access+=kv("Zuletzt gesicherte Testgenerationen","Bestätigt" if restore.get("matches_latest_fixture") else "Frühere Testgenerationen; erneut prüfen")
        policy=state.get("policy_last_result",{})
        if policy.get("at"):
            access+=kv("Letzter Sperrlogik-Selbsttest",timestamp(policy["at"]))
            access+=kv("Simulierte Prüfbedingungen",f'{policy.get("passed","—")} / {policy.get("checks","—")} bestanden')
        progress=state.get("backup_progress",{})
        if "fixture_generation" in progress:
            access+=kv("Testdatei-Generation",str(progress["fixture_generation"])+" / 2")
        if "percent" in progress:
            access+=kv("Rsync-Fortschritt",str(progress["percent"])+" %")
        if "files" in progress:
            access+=kv("Testdateien im Lauf" if state.get("backup_kind") in ("fixture","restore") else "Dateien im Bestand",str(progress["files"]))+kv("Datenumfang",capacity(progress.get("bytes")))
        if "verified_files" in progress:
            access+=kv("SHA-256-geprüfte Dateien",str(progress["verified_files"]))
        if state.get("backup_next_at"):
            access+=kv("Nächster geplanter Versuch",timestamp(state["backup_next_at"]))
        if admin and state.get("backup_enabled"):
            bd=state.get("backup_diagnostics",{})
            access+=kv("Manuelle Sicherungsnummer",state.get("backup_request_id",0))
            access+=kv("Zeitintervall",str(state.get("backup_interval_hours",0))+" h (0 = aus)")
            if bd.get("message"):
                access+=kv("Sicherungsdiagnose",bd["message"])
            if state.get("backup_allow_critical_source"):
                access+='<p class="warn">Nur manueller Rettungstest einer kritischen Quelle. Keine Produktivfreigabe.</p>'
            if requested:
                access+='<p class="warn">Auftrag übergeben. Status aktualisieren; Erfolg wird erst nach Prüfung bestätigt.</p>'
            if control_token:
                restore_button=('<button type="submit" formaction="backup/restore">Wiederherstellungstest starten</button>' if fixture.get("at")
                                else '<button type="button" disabled title="Zuerst Testdatei-Lauf abschließen">Wiederherstellungstest starten</button>')
                access+=f'''<form method="post" action="backup/start" class="detail">
                    <input type="hidden" name="token" value="{e(control_token)}">
                    <label for="backup-password">Kennwort für Sicherungsstart</label>
                    <input id="backup-password" type="password" name="password" required minlength="12" maxlength="128" autocomplete="current-password">
                    <div class="actions"><button type="submit">Sicherung starten</button>
                    <button type="submit" formaction="backup/test">Testdatei-Lauf starten</button>
                    {restore_button}<button type="submit" formaction="backup/policy">Sperrlogik testen</button></div>
                    <p class="muted">Wiederherstellungstest: liest beide Testgenerationen, kopiert nur in temporären Speicher; beide HDDs bleiben RO. Sperrlogik: simulierte Fehlerfälle ohne Festplattenzugriff.</p></form>'''
            elif state.get("backup_web_configured"):
                access+='<p class="muted">Web-Auftragskanal beschäftigt oder nicht verfügbar. Seite bei Bedarf neu laden.</p>'
            else:
                access+='<p class="muted">Für den manuellen Webstart ein Kennwort in der HA-App-Konfiguration festlegen. Alternativ neue Sicherungsnummer speichern und NCC neu starten.</p>'
            access+='<p class="muted">Alte Sicherungsstände werden nie automatisch gelöscht.</p>' 
    admin_content = ""
    if admin:
        inv = state.get("inventory", [])
        rows = "".join(f'<tr><td>{e("/dev/" + p["name"])}</td><td>{e("Ganze HDD" if p.get("device_type") == "disk" else "Partition")}</td><td>{e(p.get("label") or "—")}</td>'
                       f'<td>{e(p["filesystem"] or "Unbekannt")}</td><td><code>{e(p["uuid"] or "Unbekannt")}</code></td>'
                       f'<td>{e(capacity(p["size_bytes"]))}</td><td>{e(p["model"] or "—")}</td></tr>' for p in inv)
        table = (f'<div class="tablewrap"><table><thead><tr><th>Gerät</th><th>Typ</th><th>Bezeichnung</th><th>Dateisystem</th>'
                 f'<th>UUID</th><th>Rohgröße</th><th>Modell</th></tr></thead><tbody>{rows}</tbody></table></div>'
                 if rows else '<p class="empty">Keine USB-Dateisystemgeräte im aktuellen Inventar.</p>')
        warnings = "".join(f'<li>{e(w)}</li>' for w in state.get("warnings", []))
        if warnings:
            warnings = f'<ul class="warn">{warnings}</ul>'
        reasons = state.get("demo_reasons")
        reason_html = kv("Sicherheitslogik", ", ".join(reasons)) if reasons else ""
        if not state["demo"]:
            reason_html += kv("Einbindungsdiagnose", state.get("mount_detail", "Nicht verfügbar"))
            reason_html += kv("Mount-Prüfzeit", timestamp(state.get("mount_checked_at")))
            reason_html += kv("Kapazitätsintervall", str(state.get("capacity_interval_hours",24))+" Stunden")
            reason_html += kv("SMART-Intervall",str(state.get("smart_interval_hours",24))+" Stunden")
            reason_html += kv("Energiezustandsintervall Produktiv-HDD",str(state.get("source_power_interval_minutes",1440))+" Minuten")
            reason_html += kv("Energiezustandsintervall Backup-HDD",str(state.get("backup_power_interval_minutes",1440))+" Minuten")
            reason_html += kv("Passives I/O-Intervall",str(state.get("passive_io_interval_minutes",5))+" Minuten")
            reason_html += kv("Backup-Standby-Test: Ruhephase",str(state.get("backup_standby_hold_hours",12))+" Stunden")
            reason_html += kv("Standby-Ziel",str(state.get("standby_minutes",30))+" Minuten" if state.get("standby_timer_enabled") else "Nicht durch NCC gesetzt")
            sd=state.get("smart_diagnostics",{})
            smart_label={"starting":"Startet","monitoring":"Aktiv","disabled":"Deaktiviert","error":"Fehler","stopped":"Beendet"}.get(state.get("smart_state"),"Nicht bestätigt")
            if state.get("smart_state")=="monitoring":
                blocked=sum(r.get("smart_blocked",False) for r in state["roles"])
                if blocked == 2:
                    smart_label="Ausgesetzt (beide HDDs)"
                elif blocked == 1:
                    smart_label="Teilweise ausgesetzt"
            reason_html += kv("SMART-Überwachung",smart_label)
            if sd.get("message"):
                reason_html += kv("SMART-Diagnose",sd["message"])
            for role,label in (("source","Produktiv-HDD"),("backup","Backup-HDD")):
                row=sd.get("roles",{}).get(role,{})
                if row.get("detail"):
                    reason_html += kv("SMART "+label,row["detail"])
                if row.get("timer_detail"):
                    reason_html += kv("Timer "+label,row["timer_detail"])
            reason_html += kv("Produktiv-Blockgerät", state.get("selected_devices",{}).get("source") or "Nicht ausgewählt")
            reason_html += kv("Backup-Blockgerät", state.get("selected_devices",{}).get("backup") or "Nicht ausgewählt")
        buttons = "" if state["demo"] else ('<div class="actions"><form action="refresh" method="post">'
                       '<button type="submit">Geräte neu erkennen</button></form>'
                       '<a class="button" href="diagnostics.json" download="NCC_Diagnose.json">Diagnose herunterladen</a></div>')
        admin_content = f'''<section class="card section"><h2>Hardwarediagnose</h2>
            {kv("Kernel-Metadaten","Lesbar" if state["sysfs_ok"] else "Nicht verfügbar")}
            {kv("udev-Datenbank","Lesbar" if state["udev_ok"] else "Nicht verfügbar")}
            {kv("Produktiv-UUID",state["expected"]["source_uuid"] or "Nicht konfiguriert")}
            {kv("Backup-UUID",state["expected"]["backup_uuid"] or "Nicht konfiguriert")}
            {kv("Andere Geräte ausgeschlossen",state["non_usb_devices_excluded"])}
            {reason_html}{warnings}{buttons}</section>
            <section class="card section"><h2>Erkannte USB-Dateisystemgeräte</h2>
            <p class="muted">Geräteidentität aus Kernel-/udev-Informationen. Die Einbindungsdiagnose steht oben.</p>{table}</section>'''
    if admin and not state["demo"]:
        admin_content+=replacement_section(state.get("replacement_plan"),state)
    stale = " · Veraltet!" if state["stale"] else ""
    if not state["demo"] and state.get("smart_state") in ("error","unknown","stopped") and state.get("mount_state")=="mounted":
        smart_banner='<p class="warn">SMART-Überwachung nicht bestätigt. Keine produktiven Dateifreigaben.</p>'
    elif any(r.get("smart_level") in ("critical","warning","stale") or r.get("smart_blocked") for r in state["roles"]):
        smart_banner='<p class="warn">Achtung: Laufwerkszustand prüfen. Messwerte können veraltet sein.</p>'
    else:
        smart_banner=""
    return f'''<!doctype html><html lang="de"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="refresh" content="60">
    <title>NCC · {e(subtitle)}</title><style>{STYLE}</style></head>
    <body><main><header><div class="brand"><div class="mark" aria-hidden="true">NC</div>
    <div><h1>NAS Control Center</h1><p class="muted">{e(subtitle)} · v{e(state["version"])}</p></div></div>
    <span class="badge {tone}">{e(badge)}</span></header>
    {demo}<section class="hero {tone}"><h2>{e(state["headline"])}</h2><p>{e(state["message"])}</p>{smart_banner}
    <span class="muted">Gerätestand: {e(timestamp(state["scan_at"]))}{e(stale)}</span></section>
    <h2>Speicher</h2><div class="grid">{cards}</div>
    <section class="card section"><h2>Zugriff und Backup</h2>{access}</section>
    {admin_content}<footer>Prüfintervall {e(state["scan_interval_minutes"])} Minuten ·
    Zeitzone: {e(state.get("timezone",zone_name()))} · Anzeige aus dem Zwischenspeicher · Keine Internetdienste</footer></main></body></html>'''.encode("utf-8")


def status_text(state: dict) -> bytes:
    lines = ["NCC – NAS Control Center", "SIMULATION" if state["demo"] else "DIAGNOSEVERSION",
             state["headline"], state["message"], "", "Lesezugriff: " + ("erlaubt" if state["reads"] else "gesperrt"),
             "Schreibzugriff: " + ("erlaubt" if state["writes"] else "gesperrt"),
             "Stand: " + timestamp(state["scan_at"])]
    lines += ["Datensicherung: "+state["backup_status"],"Letzte erfolgreiche Sicherung: "+(timestamp(state["last_backup"]) if state.get("last_backup") else "Keine")]
    for role in state["roles"]:
        lines += [f'{role["name"]}: {role["message"]}', f'  Freier Speicher: {capacity(role["free_bytes"])}', f'  Messzeit: {timestamp(role["measured_at"])}', f'  SMART: {role["smart"]}', f'  SMART-Messzeit: {timestamp(role.get("smart_at"))}', f'  Energiezustand: {role["power"]}', f'  Letzte Energiezustandsprüfung: {timestamp(role.get("power_at"))}']
        if "standby_observation" in role:
            label,_=STANDBY_OBSERVATIONS.get(role["standby_observation"],STANDBY_OBSERVATIONS["unknown"])
            lines.append("  Letzte Standby-Beobachtung: "+label)
    return ("\n".join(lines)+"\n").encode("utf-8")
