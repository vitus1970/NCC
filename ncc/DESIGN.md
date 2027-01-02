# Entwicklungsplan und Sicherheitsanforderungen

NCC ist für zwei eigenständig lesbare USB-HDDs gedacht, nicht für ein RAID.
Die Produktiv-HDD hält die SMB-/Dateidaten; die zweite HDD enthält eine versionierte,
lokale Sicherung. Ein Ausfall der Produktiv-HDD darf nicht automatisch dazu führen,
dass die Backup-HDD versehentlich als Produktivlaufwerk benutzt wird.

## Geplante Sicherheitsregeln

| Zustand | Lesen | Schreiben |
|---|---|---|
| Start / Identität der Produktiv-HDD unbekannt | Nein | Nein |
| Beide Laufwerke korrekt und erfolgreich verifiziert | Ja | Ja |
| Backup-HDD fehlt, ist voll, nicht schreibbar, fehlerhaft oder unbestätigt | Ja, falls Produktiv-HDD sicher | Nein |
| Überwachung nicht vertrauenswürdig | Nein | Nein |
| Produktiv-HDD fehlt oder tatsächliche Einbindung ist unklar | Nein | Nein |
| Fehler beseitigt, Sicherung noch nicht erneut verifiziert | Ja, falls Produktiv-HDD sicher | Nein |
| Standby bei weiterhin gültigen gespeicherten Prüfergebnissen | unverändert | unverändert |

Das Policy-Modell in 0.1.0 bildet diese Regeln ab; es ist **noch keine Schreibsperre
für einen laufenden Dateidienst**. Das Produktionsprogramm 0.1.0 hat absichtlich
gar keine Dateidienste.

## Weitere Meilensteine

1. **0.1.x: Geräteerkennung und Hardwarediagnose.** Berechtigungen prüfen,
   ohne rohe Gerätedateien oder Datenpartitionen zu öffnen. Eindeutige UUIDs ermitteln.
2. **Sichere Einbindung und Messwerte.** Geräteidentität und Mount-Identität vor allen Operationen
   überprüfen; niemals in ein leeres Ersatzverzeichnis auf der System-SSD schreiben.
   Freie Kapazität über Dateisystem-Messwerte, SMART-Kompatibilität der USB-SATA-Bridges
   und Standby-Verhalten auf echter Hardware prüfen. Keine automatische Formatierung.
3. **Versionierte Sicherung.** Getrennte Generationen, unveränderter letzter erfolgreicher Stand,
   Verifikation von Inhalt bzw. Metadaten nach festgelegtem Verfahren, sichere Abbruchbehandlung.
   Aufbewahrungsregeln, Platzreserve, Wiederherstellung und Löschfolgen vor Einsatz testen.
4. **Dateizugriff.** SMB und gewünschter FTP-basierter Zugang (vorzugsweise FTPS oder SFTP;
   kein unverschlüsseltes Internet-FTP). Verbindungsmanagement für die Sperre bestehender Clients,
   offene Schreib-Handles und Hintergrundschreiben testen. Write-Gate auf tatsächlicher
   Dateizugriffsebene durchsetzen; falls Sperre nicht sicher gewährleistet werden kann,
   Dienste beenden statt nur Dashboard-Farbe oder Konfiguration zu ändern.
5. **Ausfalltests am Pi.** Kabel abziehen, HDD voll, SMART-Fehler, falsche UUID, Neustart,
   Stromausfall, Prozessabsturz, hängende USB-Bridge, Backup-Abbruch und Reconnect.
   Nur nach verifizierter neuer Sicherung freigeben. Benutzerstatus auch ohne HA-Anmeldung,
   später zusätzlich separate schreibgeschützte NAS-Status-Freigabe.

## Geplante Laufwerksruhe

- Passiver Metadatenstatus im 30-Minuten-Takt; künftig zusätzlich Ereignisse für Anschluss/Abzug,
  damit diese Fehler nicht erst beim nächsten regelmäßigen Check bemerkt werden.
- Ziel: 30 Minuten Inaktivität bis Standby, sofern USB-Hardware und Treiber dies ermöglichen.
- Täglicher Sicherungslauf; SMART-/Kapazitätsprüfungen möglichst in einem geplanten aktiven Zeitfenster.
- Gespeicherte Messwerte mit Zeitstempel statt bei jedem Browser-Aufruf eine HDD aufzuwecken.
- Fehler, abgelaufene Messwerte und ausbleibende Überwachungs-Heartbeats blockieren Neuschreiben;
  auch ein Ausfall der Überwachung selbst darf keine unkontrollierte Schreibfreigabe belassen.
- Geplante vorläufige Schwellen im Modell: 26 Stunden bis Ablauf der Backup-Bestätigung
  und Speicherplatzmessung, 32 Minuten bis Ablauf des passiven Überwachungsergebnisses,
  5 % oder 1 GiB Platzreserve (der größere Wert); die endgültigen Werte werden vor dem
  produktiven Einsatz bestätigt. Eine knappe Quellplatte erfordert einen sicheren Wartungsweg,
  da der strikte Schreibschutz auch Löschungen blockiert.

Eine tägliche Kopie lässt bei Totalausfall der Quellplatte seit dem letzten erfolgreichen Lauf
neu geschriebene Daten möglicherweise verloren gehen. Sie ist nicht gleichbedeutend mit
synchroner RAID-Redundanz. Beide HDDs vor Ort sind außerdem kein Schutz gegen Brand,
Diebstahl oder gemeinsame Strom-/Hardwarefehler.


## 0.2.0 – Umsetzung des Nur-Lese-Meilensteins

Das eigene Mount-/Netzwerk-Namespace ist absichtlich nur im Worker. PID 1 entfernt SYS_ADMIN
vor dem Start der Webinstanz; diese droppt Root und sämtliche aktiven Capabilities.
Ein Root-geschützter, flüchtiger Snapshot enthält Laufwerksgeneration, Mount-ID und
Kapazitätsmessung. Bis 0.4.0 gab es keine Steuerbefehle vom Webprozess an den Worker; ab 0.4.1 ausschließlich zwei feste Aufträge über den unten beschriebenen Kanal.
Das schrittweise Freigabemodell ist weiterhin nur ein Policy-Modell, keine produktive
Schreibfreigabe. Die spätere produktive Architektur muss Dateizugriff und Mount-Identität
gemeinsam absichern; 0.2.0 soll nur die Hardware und Berechtigungen bestätigen.

## 0.3.0 – SMART-/Energieüberwachung

Ein dritter, netzwerkisolierter Hardwareprozess fragt ausschließlich die in 0.2.0
bestätigten direkt formatierten SATA-HDDs via SAT ab. SYS_RAWIO ist für SG_IO
ATA-Pass-through nötig. Der Prozess braucht SYS_ADMIN nur für das isolierte
Netzwerk-Namespace und entfernt es vor Hardwarekommandos. Keine Web-Steuerkanäle.
Fester, vor und nach der Operation validierter Blockgeräte-FD mit DISKSEQ;
ein unbekannter Power-Mode führt nicht zu einer ungeschützten SMART-Abfrage.
Root-Cache mit zeitlich begrenzter Kenntnis des Laufwerkszustands, separaten
Zeitstempeln und nachvollziehbaren Fehlern. Timer ist opt-in, kein unmittelbarer
Spindown. Der Status für Nutzer zeigt Messwerte und Warnungen, nicht interne
Geräteinformationen. Durch den gescheiterten Test einer Bridge sollen keine weiteren
unnötigen Hardwarezugriffe erfolgen. SMART ist eine zusätzliche, nicht hinreichende
Bedingung in der später umzusetzenden Sicherungs-/Schreibfreigabe.

## 0.3.1 – Korrektur der Kommandozeile

Die JSON-Ausgabe mit Originaltext verwendet die dokumentierte Langform --json=o.
Der vorangehende Selbsttest bewertet nur die Kommandozeilenargumente mit --help
ohne Gerät; erfolgreiche Syntax bedeutet nicht, dass die USB-Bridge ATA unterstützt.
Bei Abfragefehler werden smartctl-Meldungen begrenzt und nur in der Administration
angezeigt; keine Erweiterung der Hardwareberechtigungen oder Fallback-Kommandos.

## 0.3.2 – Passive Block-I/O-Diagnose

Zusätzliche, rein lesende Kernel-Metadatenabfrage im vorhandenen SMART-Worker.
Keine neue Hardwareberechtigung, kein Netzwerk, kein ATA-Kommando. Die
validierte Gerätegeneration (dev und diskseq) wird vor und nach dem begrenzten
Lesen geprüft. Der Tracker hält nur die Basismessung und letzte Stichprobe im
Arbeitsspeicher. Unvollständige Zähler oder Reset verwerfen die Basis, statt
Nullaktivität zu behaupten. Timer-ACK setzt eine neue Basis; normale I/O und
Spindelzustand sind unabhängig. Der Vergleich benutzt das vor einer
ATA-Abfrage erfasste I/O-Fenster; Standby-Beobachtung bleibt eine historische
Antwort mit Power-Messzeit. Öffentlich nur ausgewählte Zustandsinformationen.
Die Diagnose hat keinen Einfluss auf Schreibfreigaben oder die Befehlsplanung.

## 0.3.3 – Expliziter Einmal-Standby-Test

Die zusätzliche feste SAT-Operation standby_now ist im SMART-Worker nur für
die Backup-Rolle mit beanspruchter Testnummer erreichbar. Nach bestätigten
privaten Nur-Lese-Mounts, Geräteidentität, aktuellem gesunden SMART und 30 min
ruhigem Block-I/O-Fenster wird die Nummer in /data exklusiv beansprucht und
durabel synchronisiert. Die AppArmor-Erweiterung ist auf die vierstelligen
Markerdateien beschränkt. Keine HDD-Schreibzugriffe oder HTTP-Steuerkanäle.
Erneuter passiver I/O-Vergleich unmittelbar vor der Aktion. Fehler, Timeout,
Abbruch oder bereits beanspruchte ID lösen niemals eine Wiederholung aus.
Ein angenommener Befehl ist kein Standby-Nachweis. Mindestens zwei Stunden
keine Backup-ATA-Abfrage; danach zuerst Power-Mode ohne weitere ATA-Aktion.
Der Test bleibt standardmäßig deaktiviert; keine Auswirkung auf Schreibfreigaben.

## 0.3.4 – Langes Beobachtungsfenster und SCSI-Korrelation

Je Rolle normaler Power-Zeitplan (24 h), gemeinsames SMART-Intervall (24 h)
und unabhängiger passiver Takt (5 min). Fällige vollständige Abfrage umfasst
die Energiezustandsprüfung; schlafende HDDs werden weiterhin übersprungen.
Die Backup-Abfragesperre (12 h, 1–24 h) übersteuert beide aktiven Zeitpläne;
unmittelbar nach ihrem Ablauf ist nur eine Power-Abfrage vorgesehen.
Eindeutiger Marker, strenge SMART-Aktualität und Block-I/O-Voraussetzungen
bleiben unverändert. Neustart beendet das Beobachtungsfenster, ohne die ID
erneut zu aktivieren. Mount- und Kapazitätslogik bleibt getrennt.

SCSI-Statistik liest dieselbe bestätigte Kernel-Gerätegeneration vor und nach
der Stichprobe. Kein neuer Geräte-Befehl, keine erweiterten Rechte. Die
begrenzte Änderungshistorie und die smartctl-Befehlsfenster erlauben zeitliche
Korrelation, keine sichere Attribution oder Spindelmessung. Diagnostik und
Befehlsdetails sind ausschließlich im Admin-Cache. Die Nutzeransicht behält
historische SMART-/Power-Werte mit Messzeit; weiterhin keine Dateidienste.


## 0.3.5 – Feste Startfälligkeit und getrennte SCSI-Fenster

Der Scheduler übergibt denselben monotonen Zeitpunkt für Fälligkeit und
Vergleich. Ohne vorherigen Versuch ist die erste Abfrage sofort fällig;
spätere Fristen basieren auf dem tatsächlich beendeten Versuch. Das behebt
den bei einer fortschreitenden Uhr perpetuell verschobenen Start in 0.3.4.
Alle bisherigen Power-Guards, Intervalle und Einmaltestbedingungen bleiben
unverändert.

SCSI-Zähler werden zusätzlich unmittelbar vor und nach eigenen ATA-Befehlen
gelesen. In deren Befehlsfenster kann auch parallele Aktivität enthalten sein;
sie wird nicht als Fremdaktivität gezählt. Nur neue Anforderungen außerhalb
dieser Fenster werden als Hinweis gewertet. Wiederholte Änderungen in getrennten
Fenstern innerhalb von zwei Stunden (mindestens 60 s Abstand) erzeugen eine
Admin-Warnung, keine automatische Aktion. Fehlende/gesunkene Zähler verwerfen
die entsprechende Beweisbasis. Aggregierte Zähler kennen keine Prozessidentität;
auch NCC-Mount-/Kapazitätsarbeit kann solche Anforderungen erzeugen.

Die udev-Eigenschaften des physischen Laufwerks werden nur passiv gelesen;
ID_ATA=0 ändert weder Sicherheitsentscheidung noch smartctl-SAT-Modus.
Keine Schreibregeln, Host-D-Bus-Aufrufe, Tracefs-Nutzung oder zusätzliche
Capabilities in NCC. Nur Administratoren sehen die Diagnose.

## 0.4.0 – Sicherungs-Testarchitektur und spätere Laufwerksmigration

Der isolierte Mount-Worker führt den Sicherungsauftrag aus. Nur der explizit
zugeordnete Backup-Mount darf während eines Auftrags RW werden. Alle Hardware-
Kommandos werden exklusiv gegen den SMART-Worker serialisiert. Der Scheduler
persistiert den Auftragsanspruch vor Hardwarezugriff, fehlgeschlagene oder
unterbrochene Nummern werden nicht automatisch wiederholt. Der Webprozess liest
ausschließlich atomare Cache-Daten; keine Pfade, Befehle oder Jobs per HTTP.

Dateibaum-Generationen werden nach Quell-UUID getrennt, auf derselben Backup-HDD
atomar veröffentlicht und per SHA-256 verglichen. Ein Wechsel des UUID-Paars startet
eine neue Sicherungshistorie, ohne Daten alter UUIDs zu entfernen. Keine automatische
Formatierung oder Restore. Der spätere Festplattenmanager muss die aktive Bindung
explizit wechseln, eine verifizierte Migration ausführen und die Host-udev-Regel
separat sicher aktualisieren. Diese Schnittstelle ist in 0.4.0 noch nicht vorhanden.


## 0.4.1 – Web-Auftragskanal und isolierte Testdaten

Die frühere rein einseitige Telemetrie wird nur bei aktiviertem Sicherungstest und
gesetztem separatem Kennwort um einen anonymen, gerichteten Pipe-FD ergänzt. Der
Webprozess bleibt UID 10001 ohne Capabilities. Ausschließlich der Mount-Worker
liest feste 67-Byte-Auftragsframes (B oder T, Einmal-Token); keine Pfade, Parameter,
Systembefehle, fremden FDs oder Supervisor-Tokens. Einmal-Token und frischer Heartbeat
im root-eigenen Laufzeitverzeichnis; kein Token in Diagnose oder Benutzerstatus.
Nur echte Ingress-Verbindungen, zusätzlich Kennwortvergleich, begrenzte Fehlversuche,
POST-Form und einmaliger Auftrag je Token. Kein direkter LAN-Admin-Port. Die Pipe
wird nicht an ATA-/Rsync-Unterprozesse vererbt. Der Webprozess kann keine Hardware-
prüfungen umgehen: der Root-Worker prüft Identität, SMART, private Mounts, Speicher,
Sicherungssperre und RO-Rückkehr unverändert. Kein kryptografischer Schutz gegen
eine bereits kompromittierte HTTP-Instanz; die Befehlsmenge begrenzt deren Wirkung.
Der separate Testdatei-Lauf hat ein eigenes Archiv und überschreibt weder letzte
Nutzdatensicherung noch deren Zeitplan. Testdaten nur in privatem Laufzeitverzeichnis
erzeugen, nie auf der Produktiv-HDD. Beide Snapshot-Generationen bleiben erhalten.

UTC als persistente Zeitbasis, Anzeige aus validiertem Supervisor-TZ (tzdata);
monotone Dauer, keine Zeitumstellung des Hosts und keine zusätzlichen Geräteabfragen.


## 0.4.2 – Wiederherstellungstest, Sperrlogik und Austauschplanung

Die gleiche kennwortgeschützte Pipe mit Einmal-Token kennt zwei weitere feste
67-Byte-Frames R (Restore-Test) und P (Policy-Selbsttest). Keine Pfadparameter
oder beliebigen Befehle. Der Root-Worker hält für alle Aufträge dieselbe
Hardware-Sperre. Restore erlaubt nur die beiden bestätigten Snapshot-Namen
des letzten Testlaufs desselben Paares und eine feste, begrenzte Dateimenge
mit bekannten SHA-256-Sollinhalten. Beide Mounts bleiben RO; Ziel ist allein
ein neu angelegtes privates Laufzeitverzeichnis ohne dauerhafte Nutzdaten.
Vorher und nachher bestätigte Identität und SMART beider Laufwerke, keine
Sicherungshistorie geändert. Beim Sperrtest werden die gemeinsam vom echten
Controller genutzten reinen Prüfregeln mit synthetischen Daten ausgeführt;
er beweist keinen physischen Ausfall. Fehlerpfade werden separat im CI getestet.
Der Controller fordert vor RW-Umschaltung vollständiges gesundes Backup-SMART,
beide RO-Mounts und die Mindestreserve; Quellen-Rettungsausnahme bleibt eng.

Eigene Hardwareaufträge schreiben im root-eigenen Laufzeitverzeichnis vor
Beginn und nach Ende begrenzte monotone Zeitfenster (64, mit UTC-Anzeige).
Der SMART-Worker liest nur Metadaten und bewertet überlappende SCSI-Deltas
als "backup_overlap", nicht als Verursachernachweis; fehlende oder
abgeschnittene Historie bleibt "unclassified". Nur neue Requests in
bestätigten Fenstern außerhalb der NCC-Aufträge zählen als Anhaltspunkt
für mögliche externe Zugriffe. Keine SCSI-Zähler werden zurückgesetzt.
Keine weiteren Laufwerksbefehle oder kürzeren Pollingintervalle.

Die Administration zeigt passiv aus dem Inventar mögliche nicht zugeordnete
USB-EXT4-Ganzdatenträger. Ein Kandidat ist keine Freigabe. Ausschließlich
Rohgrößenvergleich, keine Schreib-/Formatieroperation und kein API-Zugriff
zur Änderung der Supervisor-Konfiguration. Spätere Migration muss die
Quell-UUID/Archivlinie und echte Nutzdaten, unabhängige Sicherung, SMART,
Kapazität, Quarantäne sowie sichere Umschalt- und Rückfallstrategie prüfen.


## 0.5.0 – Begrenzter SMB-Entwicklungsbetrieb

Der Mountworker gibt die Quelle nur bei expliziter Schreiboption, bestätigter
Sicherung und aktueller Laufwerksgesundheit frei. NCC_Data ist das einzige
SMB-Verzeichnis (festes unprivilegiertes Dateikonto). Samba wird nach Eintritt
in die ursprüngliche Container-Netzwerk-Namespace ohne Hardware-Capabilities
in ein AppArmor-Unterprofil gestartet; ein fester Entry-Point setzt NNP vor
exec. Der Root-Mountworker benötigt im SMB-Modus den erlaubten Profilwechsel
und setzt NNP erst im SMB-Kind nach dem Wechsel. Andere Hardwareprozesse
bleiben netzwerkisoliert. Vor dem Backup wird Samba vollständig beendet und
auf zwei RO-Mounts gewechselt. Bei Fehler bleibt die Sperre bis zu einem
erfolgreichen regulären Backup erhalten. Kein kontinuierliches Spiegeln.
