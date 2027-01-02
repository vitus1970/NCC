## 0.5.0 – Optionale SMB3-Entwicklungsfreigabe
- Explizites Opt-in für SMB, Schreiben und UUID-gebundene Ausnahme für die bekannte
  SMART-Auffälligkeit der Testquelle. Backup bleibt strikt geprüft.
- Einzelkonto nccshare, separate verschlüsselte SMB3-Freigabe NCC_Data;
  Port 1445 standardmäßig nicht veröffentlicht.
- Private Mounts, eigener AppArmor-Unterprozess; Sitzungen schließen vor
  jedem Sicherungslauf und bei erkanntem Fehler, Schreibschutz bzw. Dienst-Aus.
- Neue reguläre verifizierte Sicherung erforderlich nach Störung. Keine
  automatische Migration oder FTP; keine synchrone Spiegelung.
- Passive Geräteprüfung alle 5 Sekunden nur im SMB-Modus, alte SMART-/Standby-
  Intervalle unverändert. Statusseite zeigt reale Freigabe und Entwicklungswarnung.

## 0.4.2 – Wiederherstellungstest und sichere Austauschvorbereitung

- Wiederherstellung der zwei bestätigten synthetischen Testgenerationen (auch 0.4.1)
  in temporären privaten Speicher, Soll-SHA-256 und unabhängige Kopien; beide HDDs RO.
- 15 gemeinsam mit echtem Auftrag genutzte simulierte Sperrbedingungen; keine Hardwarezugriffe
  durch Selbsttest. Zusätzliche echte Job-Startprüfung: beide RO-Mounts, vollständiges
  unauffälliges Backup-SMART und freie Reserve vor RW-Mount.
- Separate Wiederherstellungs-/Sperrtest-Ergebnisse, bisheriger Sicherungsstand und Zeitplan erhalten.
- Zeitliche Zuordnung eigener Backup-/Wiederherstellungsfenster zur passiven SCSI-Diagnose;
  keine pauschale Verursacherzuordnung oder zusätzlichen Festplattenabfragen.
- Nur lesende Austauschplanung anhand gecachter USB-/EXT4-Identität und Rohgrößenvergleich.
  Noch keine Nutzdatenmigration oder produktiven Dateifreigaben.

## 0.4.1 – Lokale Zeit und manueller Web-Auftrag

- HA-Zeitzone inklusive Sommer-/Winterzeit in Log und Oberfläche; UTC intern unverändert.
- Optionaler, kennwortgeschützter manueller Sicherungsstart aus NCC ohne Neustart.
- Separater Zwei-Generationen-Test mit synthetischen Testdateien, SHA-256 und Hardlinks.
- Letzte reguläre Sicherung und Testlauf separat, jeweils Dateizahl, Umfang und Dauer.
- Sicherheits- und Standby-Grenzen unverändert; Quelle RO, keine SMB-/FTP-Dienste.

## 0.4.0 – Sicherungstest
- Opt-in Rsync-Snapshots mit Hardlink-Wiederverwendung, SHA-256-Vergleich, syncfs,
  privater temporärer Backup-RW-Einbindung und unveränderter RO-Quelle.
- Manuelle persistente Einmalaufträge, optionaler Stundenplan, Anzeige von Phasen,
  Fortschritt, Prüfdateien und letzter erfolgreicher Sicherung.
- Frische SMART-Prüfung beim Lauf; ausschließlich bewusst manueller Rettungstest
  einer kritischen Quelle möglich. Kein Schreibzugriff bei ungesundem Backup.
- Keine automatische Löschung, keine Wiederherstellung, keine SMB-/FTP-Freigaben.
- ATA- und Sicherungszugriffe serialisiert; bestehende passive Diagnose bleibt.
- Neue Optionen standardmäßig deaktiviert.

# 0.3.5 – 01.01.2027
- Korrigierter monotonic-Zeitvergleich: erste reguläre SMART-Abfrage nach
  bestätigtem Mount sofort fällig, auch bei fortschreitender Subsekunden-Uhr.
  Keine kurzen Wiederholungen im Standby; bestehende Timer-/SMART-Sicherheitsbedingungen,
  Intervalle und Einmaltest-Ruhephase bleiben erhalten.
- Admin: ID_ATA und ID_ATA_SMART_ACCESS aus passiven udev-Metadaten;
  keine automatische Änderung von HAOS oder Firmware-SMART.
- SCSI-Zeitfenster vor und nach NCC-ATA-Befehlen getrennt kennzeichnen;
  Hinweis bei wiederholten Anforderungen außerhalb eigener ATA-Befehle.
  Kein Nachweis eines bestimmten Prozesses oder des Spindelzustands.
- Hardware-Vorbefund: UDisks2 2.10.1 erzeugte regelmäßige SMART-Zugriffe;
  eine gezielte temporäre Host-Regel (ID_ATA=0) eliminierte die beobachteten
  Zugriffe auf die Test-Backup-HDD. Keine private Gerätekennung im Repository.
- Keine neuen Rechte, Dateifreigaben, produktiven Schreibzugriffe oder Host-Steuerung.
  245 lokale automatisierte Tests bestanden; Hardwaretest der neuen Version auf HAOS/ARM64 steht noch aus.

# 0.3.4 – 31.12.2026
- Separate Power-Intervalle für Produktiv- und Backup-HDD: je 1440 min.
- Passive Block-/SCSI-Diagnose alle 5 min; SCSI-Zähler optional, begrenzte Ereignishistorie.
- Backup-Einmaltest mit konfigurierbarer ATA-/SMART-Sperre: 12 h (1–24 h).
  Erste Power-Abfrage bei Ablauf unabhängig vom normalen Power-Intervall.
- Admin: frühester nächster aktiver Zugriff, Befehlsverlauf mit Start/Ende und
  SCSI-Differenz; Protokollierung von Mount und Speicherplatzmessung.
- Warteanzeige des Standby-Tests direkt nach erfolgreicher SMART-Abfrage aktualisiert.
- Keine zusätzlichen Capabilities, keine Dateifreigaben, keine produktiven
  Schreibzugriffe; 235 lokale automatisierte Tests erfolgreich.
- ARM64-/HAOS-Hardwaretest der SCSI-Zähler und der Standby-Ursache ausstehend.

# 0.3.3 – 31.12.2026
- Expliziter, einmaliger Standard-ATA-Standby-Test nur für die Backup-HDD.
- Testnummer standardmäßig 0 (aus); dauerhafter Einmal-Marker vor Kommando.
- Aktuelles unauffälliges SMART, bestätigte RO-Mounts, ruhiges Block-I/O-Fenster
  von mindestens 30 min; erneuter passiver Vergleich vor Ausführung.
- Mindestens 120 min ohne Backup-ATA-Abfrage; ACK und erste spätere Power-Messung
  getrennt im Admin-Cache. Keine direkte Aktion für die fehlerhafte Produktiv-HDD.
- Keine zusätzlichen Capabilities, keine Dateifreigaben; eng begrenzte AppArmor-
  Dateiregel für private Marker. 218 automatisierte Tests lokal erfolgreich.
- Direkter Standby und HAOS-/ARM64-Markerberechtigung noch im Hardwaretest.

# 0.3.2 – 30.12.2026
- Passive Block-I/O-Diagnose: Geräteidentität, Messbasis, Lese-/Schreibdaten,
  Flush/Discard, laufende I/O und konservative Inaktivitätsdauer.
- Neue Messbasis nach Timer-ACK; keine falschen Nullwerte bei Reset oder fehlenden Zählern.
- Standby-Antwort separat von Timer-ACK und passivem I/O-Fenster; Admin-Details,
  kompakter Benutzerstatus. Unveränderte ATA-/SMART-/Kapazitätsintervalle.
- Keine erzwungenen Standby-Befehle, keine zusätzlichen Capabilities, keine Dateifreigaben.
- GitHub-Repository-Installation dokumentiert, private Testlabels neutralisiert.
- 194 automatisierte Tests erfolgreich; HAOS/ARM64-Hardwaretest noch offen.

# 0.3.1 – 30.12.2026
- Fehlerkorrektur: dokumentierte smartctl-Langoption --json=o statt -j=o;
  potenzielle Ursache der identischen Exitcode-1-Fehler beider HDDs.
- Syntax-Selbsttest der verwendeten smartctl-Optionen ohne Laufwerksargument.
- Detailliertere, begrenzte Admin-Fehlermeldungen, klarer Status ausgesetzter Abfragen.
- Kein zusätzlicher Hardwarezugriff, keine neuen Berechtigungen.
- 174 automatisierte Tests erfolgreich; korrigierter Aufruf am Pi noch offen.

# 0.3.0 – 30.12.2026
- Separater SMART-/ATA-Worker, SYS_RAWIO begrenzt auf Hardwareprozess, keine Web-Steuerbefehle.
- SMART-Selbstbewertung, Temperatur, Laufzeit und drei Sektorzähler, Messzeit.
- Energiezustand mit 120-minütiger Abfrage, vollständiger SMART-Lauf initial und bei Bedarf
  alle 24 Stunden im nächsten aktiven Prüffenster; kein ungeschützter Fallback.
- Optionaler ATA-Standby-Timer (30 Minuten, standardmäßig deaktiviert), ACK-Status.
- Keine erzwungenen Spindowns, keine SMART-Selbsttests, keine Dateifreigaben.
- Hardware- und USB-Bridge-Kompatibilität von 0.3.0 noch am Pi zu testen.

# 0.2.0 – 30.12.2026
- Explizit aktivierbare Nur-Lese-Einbindung zweier über Supervisor ausgewählter USB-Blockgeräte.
- UUID und Gerätegeneration direkt bestätigen, sauberen EXT4-Superblock prüfen; keine Reparaturen.
- Privater Mount-/Netzwerk-Namespace, Root-Worker, getrennte HTTP-Instanz ohne Capabilities.
- Mount-Prüfung, tatsächliche Kapazität (frei, belegt, reserviert), Messzeit, täglicher Messcache.
- Fehlerzustände verwerfen Messwerte und verhindern automatische Wieder-Einbindung.
- SYS_ADMIN und eigenes AppArmor-Profil; kein Vollzugriff, kein SMB/FTP oder Backup.
- Noch kein realer HAOS-Hardwaretest.

# 0.1.1 – 30.12.2026
- Fehlerkorrektur: direkt mit EXT4 formatierte USB-Datenträger (z. B. /dev/sda) werden ebenso
  erkannt wie Partitionen (z. B. /dev/sda1).
- USB-Topologie bleibt entscheidend, auch wenn ein USB-SATA-Adapter ID_BUS=ata meldet.
- Diagnose zeigt Gerätetyp, Bezeichnung und rohe Größe; warnt bei überlappenden Metadaten.
- Keine zusätzlichen Berechtigungen, Mounts, Dateidienste oder Festplattenbefehle.

# 0.1.0 – 29.12.2026
- Passive USB-/EXT4-/UUID-Diagnose aus Kernel- und udev-Metadaten.
- Sicherheitsmodell (Fail-Closed, Wiederfreigabe nach verifizierter Sicherung), getestet mit simulierten Zuständen.
- HA-Ingress-Ansicht und optionaler separater Benutzerstatus (HTML, Text und JSON).
- Speicherplatzanzeige mit Messzeit; echte Werte erst in einer späteren Mount-Version.
- Lokale Simulation für macOS/Linux.
- Kein Mounten, Formatieren, SMB, FTP, SMART-Befehl, Standby-Befehl oder Backup-Lauf; kein Zugriff auf HA-Konfiguration.
