# NCC – NAS Control Center

Öffentliches Entwicklungsrepository für ein schlankes NAS-Add-on für Home Assistant OS
auf dem Raspberry Pi 5. Aktueller Stand: **0.5.0** (opt-in SMB-Entwicklungstest).
Die Versionsnummer des Add-ons wird in [ncc/config.yaml](ncc/config.yaml) gepflegt.

## Stand und Sicherheit

- Zwei separat lesbare, per USB angeschlossene EXT4-Datenträger (Produktiv-HDD und Backup-HDD).
- Bestätigte, private Nur-Lese-Mounts, freier Speicherplatz und getrennte SMART-/Power-Überwachung.
- Passive Block-I/O- und optionale SCSI-Zähler (5 min), ATA-Befehlsprotokoll,
  Hinweis auf wiederholte SCSI-Anforderungen außerhalb bekannter NCC-Aufträge.
- Korrigierter monotonic-Zeitvergleich für anfängliche SMART-/Timer-Prüfung;
  udev-ATA-Metadaten sichtbar in der Administration (keine Host-Änderungen).
- Getrennte Power-Intervalle (je 24 h), konfigurierbare Ruhephase beim Standby-Test (12 h).
- Optionaler, standardmäßig deaktivierter Einmal-Standby-Test ausschließlich für die Backup-HDD.
- Optionaler inkrementeller Rsync-Sicherungstest mit SHA-256, geschützten älteren Ständen und
  manuellen oder zeitgesteuerten Läufen. Quelle während der Sicherung RO; Backup nur während des Laufs RW.
- Lokale Zeitanzeige aus der HA-Zeitzone, manueller Sicherungsstart in der Administration und
  isolierter Testdatei-Lauf mit zwei Generationen (keine Änderung der Quelle).
- Isolierter Wiederherstellungstest beider Testgenerationen mit unabhängig erwarteten SHA-256-
  Sollinhalten. Beide HDDs bleiben RO; Kopien nur im privaten Laufzeitverzeichnis.
- Ausführbarer Sperrlogik-Selbsttest (simulierte, gemeinsame Prüfregeln; keine Hardwarezugriffe),
  zeitliche Zuordnung eigener Sicherungs-/Restore-Aufträge und passive Austauschplanung.
- Optionaler SMB3-Schreibtest mit eigener Zugangskontrolle, UUID-gebundener Ausnahme und Sperre bei Sicherungsfehlern.
- FTP, Mehrbenutzerverwaltung, produktive Freigabe, Nutzdaten-Wiederherstellung und echte Migration sind noch nicht implementiert.
- Neue Optionen sind standardmäßig deaktiviert. Details und Testablauf: [ncc/DOCS.md](ncc/DOCS.md).
- Der Betrieb bleibt lokal; GitHub wird ausschließlich für Entwicklung, Tests und Bereitstellung verwendet.
- Installation und Updates über den Home-Assistant-App-/Add-on-Store; Hardwaretests und Update-Freigabe bleiben manuell.

## Installation und Updates über Home Assistant

[Repository zu Home Assistant hinzufügen](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fvitus1970%2FNCC)

Oder in **Einstellungen → Add-ons/Apps → Add-on-Store/App-Store → ⋮ → Repositories**
die folgende Adresse hinzufügen:

```
https://github.com/vitus1970/NCC
```

Der Supervisor lädt den Standardbranch und baut das Add-on auf dem Raspberry Pi
direkt aus dem Dockerfile. Kein GitHub-Konto oder Token im Add-on erforderlich.
Die Version im Store entspricht `ncc/config.yaml` des ausgewählten Branches.
Updates werden nach dessen Aktualisierung im Store angeboten. Automatische Updates
während des Hardwaretests deaktiviert lassen.

**Wechsel von der lokalen Installation:** einmalig eine neue App installieren,
UUIDs, Blockgeräte und Optionen aus der alten App lokal übertragen. Die lokale NCC
vorher stoppen und Autostart deaktivieren. Niemals beide Instanzen gleichzeitig
betreiben. Schutzmodus eingeschaltet lassen. Details: [ncc/DOCS.md](ncc/DOCS.md).

Die GitHub-Installation überträgt keine NCC-Nutzdaten, Diagnose-JSONs oder
Laufwerksinhalte an GitHub. Eine Internetverbindung ist zum Herunterladen und
Bauen von Updates erforderlich, nicht für den laufenden NAS-Diagnosebetrieb.

## Entwicklung

| Pfad | Inhalt |
|---|---|
| [ncc/](ncc/) | Vollständiger Home-Assistant-Add-on-Ordner |
| [ncc/DOCS.md](ncc/DOCS.md) | Installation und Testablauf |
| [ncc/DESIGN.md](ncc/DESIGN.md) | Architektur, Sicherheit und nächste Meilensteine |
| [ncc/CHANGELOG.md](ncc/CHANGELOG.md) | Versionshistorie |
| [ncc/tests/](ncc/tests/) | Automatisierte Tests |
| [vorschau/](vorschau/) | Statische simulierte Statusseiten |

Lokaler Test (Python 3.12 unter Linux empfohlen):

```bash
python3 -m unittest discover -s ncc/tests -v
```

Der CI-Workflow baut das Add-on-Image für AMD64, führt die Tests im Image
aus, prüft die Syntax der installierten smartctl-Version ohne Geräteargument und
erzeugt bei Erfolg ein manuell herunterladbares ZIP-Build-Artefakt.
Ein CI-Erfolg ist kein Ersatz für den HAOS-/ARM64-Hardwaretest.

Neue Entwicklungen erfolgen auf Arbeitsbranches mit Pull Request, Prüfung und
Versionshistorie. Die Version auf main wird erst nach Prüfung der Änderungen aktualisiert.
Für die Hardwaretestphase kann das ZIP im Actions-Bereich bei erfolgreichem Lauf
heruntergeladen werden; siehe [START_HIER.txt](START_HIER.txt).

Keine echten Diagnosedateien, Zugangsdaten, Festplatteninhalte, Benutzerkonten
oder sonstige private Gerätedaten in diesem Repository speichern.
