# NCC 0.5.0 – SMB-Entwicklungsbetrieb

**SMB standardmäßig aus. Nur unwichtige Testdateien verwenden.** Die bisherige
Nur-Lese-Diagnose und Sicherungsfunktionen bleiben erhalten. Keine HAOS-Änderung.

## SMB-Schreibtest einrichten

1. Aktualisieren und alle bisherigen UUIDs, Blockgeräte und Standby-Optionen
   unverändert lassen. Schutzmodus eingeschaltet lassen.
2. In der App-Konfiguration Mount, SMART und Sicherung aktivieren. Einmaliger
   Standby-Test muss 0 sein. SMB3 und SMB-Schreibtest aktivieren; eigenes
   12–128 Zeichen langes druckbares ASCII-SMB-Kennwort hinterlegen.
3. Nur bei der alten 500-GB-Testplatte: exakte Produktiv-UUID in
   „Entwicklungs-Ausnahme für kritische Produktiv-HDD“ eintragen. Das Feld
   leer lassen, sobald eine gesunde Platte verwendet wird. Die Ausnahme
   gilt für die bekannte Auffälligkeit (ein schwebender, keine ersetzten
   oder unkorrigierbaren Sektoren). Eine Änderung der Quelle setzt die Ausnahme
   außer Kraft. Backup-SMART wird niemals übergangen. Kein Kennwort in Diagnosen.
4. Im Abschnitt Netzwerk Port 1445/tcp veröffentlichen, z.B. Host-Port 1445.
   Der offizielle HA-Samba-Dienst kann dabei auf 445 weiterlaufen.
   Für Standard-SMB auf 445 den HA-Samba-Dienst zuerst stoppen, dann 1445/tcp
   von NCC auf Host-Port 445 abbilden. Nicht am Router ins Internet freigeben.
5. NCC neu starten. In der Administration einen **regulären Sicherungslauf**
   starten (nicht Testdateien, Restore oder Sperrlogik). Die bisherige
   Rettungseinstellung darf für manuelle Läufe aktiv bleiben.
   Nach diesem erfolgreichen Lauf und aktueller SMART-Bestätigung kann
   die Freigabe schreibbar werden; ohne Bestätigung bleibt sie gesperrt.
6. Mac Finder > Gehe zu > Mit Server verbinden:
   `smb://homeassistant.local:1445/NCC` (bei Host-Port 445 ohne Port).
   Benutzer `nccshare`, eigenes SMB-Kennwort. SMB3-Verschlüsselung obligatorisch.
   Windows normalerweise Host-Port 445 verwenden. Kein Gastzugriff,
   kein SMB1, keine Backup-Freigabe, kein NetBIOS.
7. Kleine wertlose Datei anlegen, öffnen, umbenennen und löschen. Eine zweite
   Datei anlegen und einen regulären Sicherungslauf starten. Während des Laufs
   wird SMB geschlossen, die Quelle RO gemountet. Nach erfolgreicher Prüfung
   und erneutem Start ggf. im Client neu verbinden. Prüfen, ob Dateizahl und
   gesicherte Größe passen. Keine USB-HDD im Schreibbetrieb abziehen.

### Sicherheitsgrenzen

- Die Freigabe zeigt ausschließlich den neu angelegten Ordner NCC_Data auf
  der bestätigten Produktiv-HDD. NCC übernimmt keine bereits vorhandenen
  Verzeichnisse mit unpassender Eigentümerschaft. Die Sicherung erfasst
  weiterhin den gesamten zulässigen Quell-Dateibestand.
- Der SMB-Prozess läuft in derselben privaten Mount-Namespace wie der
  Root-Mountworker, aber in der ursprünglichen Container-Netzwerk-Namespace,
  in separatem AppArmor-Unterprofil, mit reduzierten Linux-Capabilities und
  no_new_privs. Bei unbestätigter Isolation wird der Dienst nicht freigegeben.
- Alle 5 Sekunden passive Identitäts-/Mountprüfung im SMB-Modus; kein
  zusätzlicher SMART-Befehl, keine periodische Verzeichnisabtastung. SMART-
  und Kapazitätsintervalle wie vorher; veraltete SMART-Daten sperren
  Schreibzugriff. Eventuell wachende HDDs durch externe Prozesse bleiben
  möglich. Beim Start/Mountwechsel, Sicherung und realem Zugriff wachen HDDs auf.
- Bei Gesundheits-/Sicherungsfehler laufende SMB-Sitzungen schließen, dann
  soweit sicher die Quelle RO einbinden und ausschließlich lesend anbieten.
  Bei Mount-/Identitätsfehler komplette Freigabe aus. Nach einer erkannten
  Störung braucht es eine neue erfolgreiche reguläre Sicherung.
- Dateischreiben und Backup sind **nicht synchron**. Änderungen seit der
  letzten erfolgreichen Sicherung können bei plötzlichem Quellplattenausfall
  verloren gehen. Erkennung ist nicht augenblicklich (passive Prüfzyklen,
  SMART-Intervalle); kein echtes RAID1. Entwicklungsmodus abschalten, wenn
  technische Tests abgeschlossen sind. Ein fester Benutzer; Mehrbenutzer-
  Verwaltung, FTP und echter Nutzdaten-Restore in späteren Versionen.
- Bei Fehlern: keine Schutzmaßnahmen des HAOS abschalten. NCC-Diagnose und
  Protokoll herunterladen. Bei abgeschaltetem SMB bleiben reine Diagnose/
  Backup-Tests wie bisher möglich.

## Historische Dokumentation 0.4.2 und früher

Die folgenden Abschnitte beschreiben die damaligen Nur-Lese-/Sicherungs-
Testversionen. Aussagen wie „keine Dateifreigabe“ und „Quelle immer RO“ gelten
in 0.5.0 weiterhin bei deaktiviertem SMB, nicht für den expliziten SMB-Schreibtest.

## Neu in 0.4.2: Wiederherstellung, Sperrlogik und Austauschplanung

Bei Update von 0.4.1 alle Optionen und Laufwerksidentitäten unverändert lassen.
Die bereits erfolgreichen Testgenerationen und bisherigen Nutzdaten-Sicherungsstände
bleiben erhalten (solange das konfigurierte Laufwerkspaar unverändert ist). Kein
neues Kennwort und keine neue Sicherungsnummer notwendig. Die bisherige Kennwort-
Einstellung schützt nun vier feste manuelle Aufträge.

1. In der NCC-Administration unter „Zugriff und Backup“ **Wiederherstellungstest starten**.
   Voraussetzung: letzter erfolgreicher Testdatei-Lauf desselben Paares (auch aus 0.4.1).
   NCC liest ausschließlich dessen zwei bekannte, private Testgenerationen, prüft
   Verzeichnisstruktur, Dateityp, Größe, Berechtigung und unabhängig bekannte
   SHA-256-Sollinhalte. Kopiert beide Generationen per Rsync in ein neues privates
   temporäres Laufzeitverzeichnis und prüft erneut die Sollinhalte – einschließlich
   der im zweiten Stand geänderten, neu angelegten bzw. gelöschten Dateien. Die
   wiederhergestellten Dateien dürfen keine Hardlinks zu den Archivdateien sein.
   Erwartet: 2 Generationen, 6 Dateien, 2.097.212 Byte (logische Größe beider Stände).
   Das Testziel wird danach entfernt; beide HDDs bleiben den ganzen Lauf RO.
   Frische SMART-Prüfung beider HDDs vor und nach dem Test; die bestehende manuelle
   Rettungsausnahme für die kritische Quelle bleibt unverändert. Backup muss
   gesund sein. Es handelt sich nicht um eine Wiederherstellung echter Nutzdaten,
   Berechtigungen oder einer kompletten Festplatte.
2. Nach Abschluss und Freigabe des Auftragskanals **Sperrlogik testen**.
   Der Selbsttest führt 15 simulierte Prüfbedingungen aus (fehlendes Laufwerk,
   falscher Mountmodus, fehlerhaftes/unklares/unvollständiges SMART, Platzmangel,
   begrenzte manuelle Rettungsausnahme sowie positive Gegenproben). Er nutzt dieselben
   reinen Prüfregeln wie der reale Job. Kein SMART-Befehl, Mountwechsel oder
   HDD-Zugriff durch den Selbsttest. Reale Geräteausfälle sind dadurch nicht
   vollständig nachgestellt; CI testet zusätzlich Controller-/Mountfehler.
   Keine HDD bei eingeschaltetem oder laufendem Sicherungsdienst abziehen.
3. Diagnose herunterladen. Wiederherstellung und Sperrlogik haben eigene Ergebnis-
   felder, ohne regulären Sicherungszeitplan oder letzten Nutzdatenstand zu ändern.
   Eine neue Testgeneration muss erneut wiederhergestellt werden; frühere
   Testergebnisse bleiben gekennzeichnet.
4. Unter **Festplattenaustausch vorbereiten** zeigt NCC aus gecachten Kernel-/udev-
   Metadaten die zugeordneten HDDs und mögliche zusätzliche, nicht zugeordnete
   USB-EXT4-Ganzdatenträger mit Rohgrößenvergleich. Keine Schreib-/Formatierfreigabe,
   kein Identitätswechsel, kein Mount neuer Laufwerke und keine Konfigurationsänderung.
   Kapazität, SMART, Archivlinie (alte Quell-UUID), geprüfter nichtleerer Nutzdatenstand
   und ein sicherer Migrationsablauf bleiben Gegenstand einer späteren Version.
5. Die bisherigen langen Intervalle und der Standby-Timer bleiben unverändert.
   Das zusätzliche begrenzte Laufzeitprotokoll der eigenen NCC-Aufträge korreliert
   passive SCSI-Messfenster zeitlich. Bei Überlappung sind gemischte Zugriffe
   möglich; sie werden nicht als gesicherte Fremdzugriffe oder ausschließlich NCC
   ausgegeben. Unvollständige Historie bleibt unklassifiziert. Keine zusätzlichen
   HDD-Abfragen zur Zuordnung; das tatsächliche Aufwachen beim Wiederherstellungstest
   ist erwartungsgemäß.

## Neu in 0.4.1: Test ohne Neustart und lokale Zeit

Bei bereits installierter 0.4.0: Einstellungen unverändert lassen, manuelle
Sicherungsnummer und Automatik auf 0 setzen. Sicherung aktiviert lassen, Standby-Einmaltest = 0.
Optional in der HA-App-Konfiguration **Kennwort für Sicherungsstart** festlegen (eigenes
starkes Kennwort, 12–128 Zeichen; leer = aus), speichern und NCC einmal neu starten.
In der NCC-Administration unter „Zugriff und Backup“ das Kennwort eingeben, dann:

- **Sicherung starten:** regulärer manueller Lauf, gleiche Schutzregeln wie vorher.
- **Testdatei-Lauf starten:** ca. 1 MiB synthetische Dateien im privaten Laufzeitverzeichnis,
  zwei echte Rsync-Generationen unter NCC_Backup/fixture-<Quell-UUID>/ auf der Backup-HDD.
  Prüft SHA-256, Hardlink unveränderter Datei, gleich große Datei mit gleichem Zeitstempel
  und geändertem Inhalt sowie Erhalt einer gelöschten Datei im alten Stand. Keine
  Änderung der Quell-HDD oder ihres Archivs, kein Test der Übertragung echter Quell-Nutzdaten.
  Die Teststände bleiben erhalten, ältere Stände werden nicht automatisch gelöscht.
  „Letzte erfolgreiche Sicherung“ bleibt der letzte reguläre Lauf; Testlauf wird separat angezeigt.

Nach Auftragsübergabe ggf. die Seite neu laden (automatische Aktualisierung jede Minute).
Nur bestätigter Abschluss zählt als Erfolg. Bei Beschäftigung/Fehler kein neuer Auftrag;
nach Abschluss und mindestens 30 Sekunden erst wieder anfordern. Bei Neustart wird ein
nicht begonnener Webauftrag verworfen. Beide HDDs werden nur bei tatsächlichem Lauf
für frisches SMART gezielt geweckt; die regulären Standby-Regeln bleiben erhalten.
Quelle bleibt RO; nur die Backup-HDD wird während des Auftrags RW. Kritische Quelle
nur bei aktivierter manueller Rettungsausnahme; Backup muss stets gesund sein.

Zeiten in Oberfläche, Textstatus und neuem Protokoll verwenden die von HA gesetzte Zeitzone
(z.B. Europe/Berlin, automatische Sommer-/Winterzeit). Diagnose-JSON, Dateinamen und
persistente Auftragszeiten bleiben UTC. Bei fehlender/ungültiger Zone ist UTC der sichere
Fallback; alte Protokollzeilen werden nicht umgeschrieben. Dauer wird monoton gemessen;
0.4.0-Ergebnisse ohne Dauer bleiben ohne Zeitwert.

## Erster Test auf HAOS

1. Im App-Store auf Version 0.4.2 aktualisieren. Sicherung zunächst ausgeschaltet lassen.
   Die vorhandene Diagnose mit zwei RO-Mounts, SMART und Standby prüfen.
2. In NCC → Konfiguration: Nur-Lese-Einbindung, SMART und die beiden korrekten USB-EXT4-UUIDs/
   Geräte unverändert lassen. Backup-Standby-Testnummer = 0.
3. **Datensicherung (Testbetrieb) aktivieren** = ein; **Manuelle Sicherungsnummer** = 1
   (oder eine andere bisher in 0.4.x unbenutzte Nummer); **Automatische Sicherung** = 0.
4. Normale Voraussetzung sind unauffällige SMART-Werte auf beiden HDDs. Nur für einen
   bewussten manuellen Rettungstest einer bekannten kritischen Quelle kann „Kritische
   Produktiv-HDD … erlauben“ aktiviert werden. Die Backup-HDD muss auch dann gesund sein.
   Keine wertvollen Daten auf einer bereits kritischen HDD verwenden.
5. Speichern und NCC neu starten. Die Seite aktualisiert sich alle 60 Sekunden; die Sicherungs-
   phase, Rsync-Fortschritt und geprüfte Dateien werden angezeigt. Der Lauf weckt beide HDDs
   gezielt für frische SMART-Diagnose und Dateiübertragung. Der Standby-Timer bleibt unverändert.
6. Erwartet: checking → scanning → copying → verifying → committing → closing → success,
   danach beide private RO-Mounts. Auch eine leere Quelle (nur lost+found) kann einen leeren
   Sicherungsstand erfolgreich erzeugen; das prüft aber noch keine Nutzdatenübertragung.
7. Diagnose herunterladen. Für erneuten manuellen Lauf eine neue Nummer setzen, speichern,
   NCC neu starten. Die alte Nummer bleibt dauerhaft verbraucht, auch bei Fehler oder Abbruch.
   Eine fehlgeschlagene Sicherung wird nie als Erfolg angezeigt.

## Optionen 0.4.2

| Schlüssel | Bedeutung | Standard |
|---|---|---|
| backup_enabled | Opt-in Testbetrieb | false |
| backup_request_id | 0 = aus; 1–9999 einmaliger Auftrag | 0 |
| backup_interval_hours | 0 = aus; 24–720 Stunden zwischen Versuchen | 0 |
| backup_web_password | Optionales separates Kennwort für Web-Aufträge | leer |
| backup_allow_critical_source | Nur manueller Rettungstest bei eindeutig kritischer Quelle | false |

Manuelle Aufträge haben Vorrang. Ein aktivierter Zeitplan startet den ersten Versuch,
wenn noch kein Versuch für dieses Laufwerkspaar verzeichnet wurde; weitere Versuche
sind ab dem letzten Start fällig. Die gespeicherten Zeiten sind UTC; der Zeitplan ist
ein Stundenintervall, kein Kalendertermin. Kein dauerhaftes Hochfrequenz-Polling der
Festplatten: die Steuerung prüft die Fälligkeit im RAM bzw. Add-on-Datenverzeichnis.
Der gleichzeitige Standby-Einmaltest ist nicht erlaubt. Ein nicht bestätigter SMART-
Zustand blockiert die Sicherung; „kritische Quelle erlauben“ ist keine automatische Ausnahme.

## Speicher- und Sicherheitsmodell

Quelle bleibt immer RO. Nach frischer SMART-Prüfung beider eindeutiger USB-EXT4-Geräte
wird nur Backup aus- und RW wieder eingehängt; danach synchronisiert, ausgehängt und
erneut RO eingebunden. Private Namespaces, AppArmor und Blockgeräteidentität bleiben
zwingend; niemals Schutzmodus abschalten. Der HTTP-Prozess hat keine Laufwerks-/Schreibrechte; nur ein eingeschränkter, optionaler Auftragskanal für vier feste Jobs, mit Kennwort und Einmal-Token. Keine Pfade oder Systembefehle vom Web.
Rsync läuft ohne Netzwerk in demselben privaten Namespace mit reduzierten Linux-Capabilities.

Unter `NCC_Backup/source-<Quell-UUID>/snapshot-<UTC>-<ID>/` auf der Backup-HDD liegt pro
Erfolg ein vollständiger Dateibaum. Unveränderte Dateien können als Hardlinks zum
letzten bestätigten Stand gespeichert werden. Kein --delete, kein --inplace, keine
automatische Aufräumaktion. Gelöschte oder überschriebenen Dateien bleiben in älteren
Ständen, sofern diese vorhanden sind. Unfertige Stände heißen `incomplete-...` und werden
nicht als frühere Sicherungen benutzt. Das Add-on speichert Auftragsstatus und letzte
erfolgreiche Generation auf seiner eigenen persistenten Datenpartition. Ein neuer
Laufwerkspaarwechsel beginnt mit einem vollständigen Stand, ohne alte Stände zu löschen.

Der SHA-256-Vergleich prüft Dateiinhalt und Namens-/Verzeichnisstruktur zwischen Quelle
und neuem Stand; er liest den gesamten Bestand. Das spart Speicherplatz, aber nicht
alle Lesezugriffe. Der Stand wird erst nach Vergleich und syncfs veröffentlicht;
Erfolg wird erst nach gesunder Nachprüfung und Rückkehr zu RO gemeldet. Bei Fehler nach
Veröffentlichung (z.B. RO-Mount fehlgeschlagen) kann ein bereits geprüfter Ordner
vorhanden sein, der aber nicht als letzter bestätigter Stand gespeichert und nicht wiederverwendet wird.
Normale Dateien und Verzeichnisse werden unterstützt, Verzeichnis lost+found im
Wurzelverzeichnis wird ignoriert. Symbolische Links/Spezialdateien führen zum Abbruch.
Zeiten werden soweit durch rsync unterstützt erhalten; Eigentümer, ACL, xattrs und
ursprüngliche Berechtigungen sind in diesem Test keine Wiederherstellungsgarantie.
Sicherungsdateien erhalten private Root-Berechtigungen. Hardlinks zwischen Quell-
Dateien werden nicht als solche nachgebildet. Keine automatische Aufbewahrungs-/Löschpolitik.

Bei Platzmangel, I/O-Fehler, Identitätswechsel, fehlender SMART-Bestätigung oder
Abbruch bleibt die Quelle RO und die letzte bestätigte Sicherung erhalten.
Ein im Kernel blockierter I/O kann eine saubere Beendigung verzögern; nicht einfach
USB-Geräte abziehen. Ein erfolgreich geprüfter Stand ist kein Ersatz für ein
unabhängiges Offline-/Offsite-Backup. Die konkrete RW-Mount-/AppArmor-Funktion auf
HAOS ARM64 muss noch mit echter Hardware getestet werden; keine produktive Nutzung.

---

## Historische Hardware-Dokumentation 0.3.5

Die folgenden Hardware- und Standby-Abschnitte dokumentieren den vorherigen Stand;
Aussagen zu ausschließlich RO-Mounts gelten bei deaktiviertem Sicherungstest.


**Entwicklungs- und Hardwaretest**, kein produktiver NAS-Server. Vorher HA-Sicherung
erstellen und wichtige Daten separat sichern. Beide HDDs sollen ausschließlich NCC
zur Verfügung stehen. Kein Formatieren, Reparieren oder Schreib-Mount.

## Installation über das offizielle NCC-GitHub-Repository

Repository-Adresse: `https://github.com/vitus1970/NCC`. Unter Einstellungen →
Add-ons/Apps → Add-on-Store/App-Store → ⋮ → Repositories hinzufügen. Die
Repository-NCC auswählen, installieren und auf die angezeigte Versionsnummer achten.
Das Image wird anhand des Dockerfile lokal gebaut; GitHub wird nicht als
Datenserver verwendet. Keine Zugangsdaten bei GitHub oder HA hinterlegen.

### Einmaliger Wechsel von lokalem NCC zur Repository-Installation

1. HA-Sicherung einschließlich NCC erstellen. Lokale NCC-Quellen zusätzlich
   separat aufbewahren. In der bisherigen NCC-Konfiguration alle Optionen als
   YAML bzw. Screenshots lokal sichern: beide UUIDs, beide Gerätepfade, Intervalle,
   Standby-Timer, Nur-Lese-Mount, SMART und Benutzerstatus. Ggf. Hostport 8098
   separat vermerken. Keine Geräteinformationen oder Diagnose-JSON ins öffentliche
   Repository einstellen.
2. Alte lokale NCC-Instanz stoppen, Autostart und Watchdog (falls angeboten)
   deaktivieren. Alte Instanz installiert lassen, damit ein Rückwechsel möglich ist.
3. Repository wie oben hinzufügen, NCC dort installieren. Die Repository-Instanz
   hat eine eigene App-ID und eigene Optionen. Vor dem ersten Start Werte aus
   Schritt 1 übernehmen, explizite Blockgeräte nochmals anhand der UUIDs prüfen.
   Nur die vorgesehenen USB-HDDs auswählen, nie die HAOS-Systemplatte.
4. Schutzmodus eingeschaltet lassen. Nur-Lese-Mount und SMART wie bisher
   konfigurieren; bei zuvor bestätigter Timer-Konfiguration darf dieser beibehalten
   werden. Autoupdates zunächst aus. Bei Bedarf Benutzerstatus und Hostport
   separat aktivieren; keine Internet-Portweiterleitung. Bei der neuen Ingress-
   Seite kann sich der Sidebar-Eintrag ändern.
5. Nur die neue NCC starten. Beide Mounts, SMART, Kapazität, Energiezustand und
   Protokoll kontrollieren. Bei einem Fehler neue Instanz stoppen und erst dann
   die alte lokale Instanz wieder starten. Nie beide gleichzeitig betreiben.
6. Erst nach erfolgreichem Test die alte lokale Installation optional deinstallieren.
   Keine HDD formatieren oder Datenordner löschen. Die zwei USB-Dateisysteme
   bleiben unverändert.

### Künftige Updates

Neue Versionen erscheinen nach Aktualisierung des gewählten GitHub-Branches
und Neuladen des Stores. Vor dem Update sichern, Versionshinweise lesen, dann
Update in der Repository-NCC auslösen. Keine ZIP-Dateien mehr manuell kopieren.
Optionen innerhalb derselben Repository-Installation bleiben in der Regel
erhalten; bei neuen Optionen überprüfen. Im Hardwaretest keine automatischen
Updates aktivieren. Ein Wechsel zu einem anderen Repository bzw. einer anderen
Branch-URL kann eine andere App-ID ergeben: nicht als In-Place-Update behandeln.

## Einmaliger Backup-Standby-Test (optional, ab 0.3.3)

Dieser Hardwaretest soll klären, ob das USB-SATA-Gehäuse den direkten
ATA-STANDBY-IMMEDIATE-Befehl unterstützt. Der zuvor gesetzte Firmware-Timer
bleibt unverändert. Ein angenommener Befehl beweist noch keine ruhende Spindel.

1. Über den Home-Assistant-Store auf 0.3.5 aktualisieren. Beide privaten
   Nur-Lese-Mounts, richtige USB-Geräte und SMART überprüfen. Die bisherige
   Standby-Timer-Konfiguration kann beibehalten werden.
2. In der Add-on-Konfiguration `backup_standby_test_id` (Backup-HDD:
   einmalige Standby-Testnummer) auf eine neue ID (z. B. 2 nach Test 1) setzen, speichern, NCC neu
   starten. 0 bedeutet deaktiviert. Verwende nur eine bisher unbenutzte
   Nummer (1–9999); eine verbrauchte Nummer wird nicht wiederholt.
3. Die Backup-HDD muss beim letzten normalen Power-Test aktiv gemeldet
   und mit unauffälligem SMART (Messung nicht älter als 2 h, Sektorzähler
   explizit 0) bestätigt sein. Mindestens 30 Minuten ohne beobachtete
   normale Block-I/O und ohne laufende Operation sind erforderlich.
   Die passive I/O-Diagnose prüft standardmäßig alle 5 Minuten; der tatsächliche
   Ausführungszeitpunkt kann später liegen. Niemals beide HDDs parallel
   von anderen Add-ons oder Hostprozessen verwenden.
4. In der Administration unter Backup-HDD → Einmaliger Backup-Standby-Test
   warten, bis der Befehl als angenommen bzw. bereits Standby gemeldet angezeigt
   wird. Es ist möglich, dass der Test wegen unbekannter Messwerte, I/O oder
   fehlerhafter Gesundheit nicht ausgeführt wird. Bei fehlgeschlagener oder
   unsicherer Ausführung gibt es keine Wiederholung.
5. Nach dem Befehl mindestens die konfigurierte Ruhephase (Standard 12 Stunden)
   keine ATA-/SMART-Abfrage durch NCC an die Backup-HDD. Der früheste nächste
   Abfragezeitpunkt steht in der Administration. Beobachte
   die HDD möglichst direkt: Geräusch, Vibration oder Leistungsaufnahme,
   nicht nur LED. Nicht neu starten oder andere Hardwarekommandos ausführen.
   Der Neustart unterbricht das Beobachtungsfenster; die Test-ID bleibt verbraucht.
   Die Speicherplatzmessung ist unabhängig (24 h Standard); ein kürzeres Intervall
   kann während der Ruhephase zu einem Dateisystemzugriff führen.
   Die Produktiv-HDD wird weiterhin regulär überwacht und erhält niemals
   den direkten Standby-Befehl.
6. Erst nach diesem Fenster folgt eine abgesicherte Energieabfrage (auch wenn das
   reguläre Power-Intervall länger ist)
   ohne vollständige SMART-Messung oder unmittelbares Setzen des Timers.
   Das Ergebnis erscheint separat unter dem Test. Auch diese Abfrage kann
   die HDD bei manchen USB-Bridges wecken. Protokoll und Diagnose-JSON
   privat bereitstellen. Danach die Testnummer wieder auf 0 setzen und
   Konfiguration speichern (erst nach Ende des Beobachtungsfensters).

Die Einmaligkeit wird durch eine exklusiv angelegte, vor dem ATA-Befehl
synchronisierte Markierungsdatei im privaten HA-Add-on-Datenverzeichnis
sichergestellt. Bei Beschreibbarkeits-/Sicherheitsfehler oder I/O-Änderung
wird kein Befehl ausgeführt; ein bereits beanspruchter ID darf nicht
wiederverwendet werden. Auch nach Timeout, Abbruch oder Neustart wird der
gleiche Test nicht erneut ausgeführt, solange die Add-on-Daten erhalten
bleiben. Ein Restore eines älteren Backups oder eine Neuinstallation kann
die Marker verlieren; Testnummer dann auf 0 stellen. Keine Marker oder
Festplatteninhalte werden auf GitHub übertragen. Keine erweiterten
Linux-Capabilities und keine Schreib-Mounts; AppArmor erlaubt nur die
präzise benannten privaten Marker. Keine Testauslösung über HTTP.

## Manuelles Update von 0.3.4 (oder früher; nur als Rückfallweg)

1. NCC stoppen.
2. ZIP entpacken und den gesamten Ordner `ncc/` über den vorhandenen lokalen Ordner
   `/addons/ncc/` kopieren. Vorhandene Dateien ersetzen. Ordner, Slug und Konfiguration
   bleiben gleich. Insbesondere config.yaml, Dockerfile, apparmor.txt und app/ aktualisieren.
3. Im Add-on-Store nach Updates suchen, NCC öffnen und auf 0.3.5 aktualisieren.
   Der Image-Build installiert smartmontools. Falls das Update nicht angezeigt wird,
   App-Store neu laden und erneut suchen.
4. **Schutzmodus eingeschaltet lassen.** UUIDs und Blockgeräte entsprechen der bisherigen
   Konfiguration; kontrollieren, nicht auf die HAOS-Systemplatte umstellen.
   Nur-Lese-Einbindung eingeschaltet lassen. SMART-Überwachung aktivieren;
   Bei bereits erfolgreich getesteter 0.3.1-Konfiguration darf der aktivierte
   Standby-Timer beibehalten werden. Bei Neuinstallation zunächst **aus** lassen.
5. Speichern und starten. Nach ca. einer Minute Administration öffnen. Bei langsamem
   USB-Adapter kann die Abfrage länger dauern oder mit einer Fehlermeldung abbrechen.
   Beide freien Kapazitäten wie bisher, SMART-Werte und zuletzt gemessene Energiezustände
   kontrollieren. Diagnose-JSON und Protokoll herunterladen.
6. Nach erfolgreichem SMART-/Power-Mode-Test kann „Standby-Timer setzen“
   mit 30 Minuten aktiviert werden. Speichern, NCC neu starten. Timer wird je HDD nur
   einmal pro Start gesetzt, wenn sie wach und SMART unauffällig ist. Bei Standby wartet
   NCC auf einen späteren aktiven Zustand. Bei nicht unterstützter oder fehlgeschlagener
   Power-Abfrage keine ungeschützten Folgeabfragen.
7. HDDs nicht benutzen. Nach dem nächsten Power-Mode-Intervall (Standard 1440 Minuten)
   erneut Status und Messzeiten kontrollieren. Die Anzeige selbst greift nicht auf
   HDD-Messwerte zu, sondern liest nur den Cache. Falls ein USB-Gehäuse trotz Abfrage
   aufwacht, Beobachtung mitteilen; keinen ungeschützten Hardwarebefehl ausführen.
8. Nach mindestens einem vollen Energiezustands-Intervall (am besten zwei, Standard
   24 bzw. 48 Stunden), beide I/O-Diagnoseabschnitte, Protokoll und Diagnose-JSON senden.
   Nicht neu starten oder zwischenzeitlich SATA-Kommandos ausführen. Die Messbasis
   beginnt bei jedem Neustart erneut.

Bei Neuinstallation zuerst ohne Mount starten, die beiden UUIDs anhand der Inventarliste
und passenden Blockgeräte auswählen. Erst dann Nur-Lese-Einbindung aktivieren.
Die zwei bereits erfolgreich getesteten direkt EXT4-formatierten USB-SATA-HDDs sind
die Zielgeräte für diesen SMART-Test. 0.3.1 verweigert SMART für partitionierte
Dateisystemgeräte (Mount-Diagnose bleibt unabhängig verfügbar).

## Neue passive I/O- und Standby-Diagnose ab 0.3.2

Der bestehende SMART-Worker liest Linux-Kernel-Zähler in
`/sys/class/block/<Gerät>/stat`, jeweils mit Abgleich von dev und diskseq vor
und nach dem Lesen. Nur bei bestätigtem Nur-Lese-Mount und unveränderter
Geräteidentität. Kein Öffnen von /dev für diese Statistik, keine neuen
Capabilities, kein zusätzlicher Prozess oder ATA-Befehl. Die Messung läuft
im bestehenden passiven Worker-Takt (maximal 30 Minuten, bei kleinerem
konfiguriertem Scanintervall entsprechend kürzer).

- Eine neue Messbasis entsteht bei Start bzw. nach erfolgreichem Timer-ACK.
  Vor dem ersten Vergleich gibt es keine scheinbaren Nullwerte.
- Lese-/Schreibvorgänge, Datenmengen (Kernel-Sektoren zu 512 Byte), Flush,
  Discard und laufende I/O werden getrennt angezeigt. Die Werte sind Differenzen
  gegenüber der Messbasis, nicht lebenslange Hardwarezähler.
- Ein Rückgang eines kumulativen Zählers oder eine fehlgeschlagene Messung
  verwirft die Messbasis; nach Wiederkehr gilt nur noch die neue Beobachtung.
- „Ohne beobachtete Block-I/O“ ist eine konservative Dauer seit der letzten
  Messbasis bzw. seit einem Messfenster mit Aktivität. Kein exakter Zeitpunkt
  des letzten physischen Zugriffs. Eine Null-Differenz bestätigt keinen Standby:
  ATA-/SCSI-Passthrough und USB-Bridge-Eigenaktivität sind nicht vollständig in
  normalen Block-I/O-Zählern erkennbar.
- Der Timer-ACK bestätigt nur die Annahme des Befehls. „Standby gemeldet“ ist
  die letzte ATA-Energiezustandsantwort, kein mechanischer Nachweis.
  „Aktiv trotz ruhigem Block-I/O-Fenster“ bedeutet: Vor der letzten
  ATA-Abfrage war mindestens die Zielzeit ohne beobachtete Block-I/O vergangen.
  Das ist ein Diagnosehinweis, kein Nachweis eines defekten Timers.
- Die ausführlichen Zähler sind nur in der Administration und dem Admin-JSON
  sichtbar. Benutzerstatus zeigt nur die letzte Standby-Beobachtung.
- Bei deaktiviertem Einmaltest keine direkten Standby-Befehle. Bei kritischem
  SMART wird kein Timer gesetzt; Lese- und Schreibfreigaben bleiben gesperrt.

## Fehlerbehebung 0.3.1

Bei beiden HDDs lieferte 0.3.0 den Exitcode 1. Der Kurzoptionsaufruf
`-j=o` übergibt an den smartctl-Argumentparser den falschen Wert `=o`.
0.3.1 verwendet die dokumentierte Langform `--json=o`.
Alle verwendeten Befehlsvarianten werden vor dem ersten Zugriff mit `--help`
(ohne Laufwerksargument) auf zulässige Syntax geprüft. Die Admin-Diagnose und
der Log enthalten bei Fehlern begrenzte, bereinigte smartctl-Meldungen.
Bei ausgesetzten ATA-Abfragen wird das klar im Status angezeigt. Es werden
keine Rechte erweitert und keine ungeschützten Hardware-Kommandos versucht.

## Erweiterte Diagnose in 0.3.4

- Passives Block-I/O und optionale SCSI-Zähler alle fünf Minuten, ohne Blockgeräte
  zu öffnen. Die SCSI-Zähler iorequest_cnt, iodone_cnt, ioerr_cnt werden nur aus
  der passenden Kernel-Gerätegeneration unter /sys/class/block gelesen.
  Fehlende, nicht lesbare oder unplausible Zähler gelten als unbekannt, nicht als
  null. Bei Reset neue Basis. SCSI-Summen können auch ATA-Passthrough enthalten;
  sie erfassen nicht zwingend jeden USB-Befehl und benennen keinen Verursacher.
- Die Diagnose enthält die letzten 32 SCSI-Änderungsfenster pro HDD, außerdem die
  letzten 24 smartctl-Aufrufe je HDD mit Operationsart, Start, Ende, Ergebnis,
  SCSI-Differenz im Befehlsfenster (falls verfügbar). Eine Differenz kann auch
  gleichzeitige externe Aktivität enthalten. Die letzten Messungen bleiben
  flüchtig, werden beim Neustart verworfen und sind nur in der Administration
  verfügbar. Eine fehlende Differenz ist kein Beweis für null Befehle.
- Im Log werden die von NCC gestarteten smartctl-Operationen sowie Mount,
  Kapazitätsmessung und Unmount mit Zeitstempeln protokolliert.
  Der nächste geplante frühestmögliche ATA-/SMART-Zugriff und die nächste
  Kapazitätsmessung werden pro Rolle angezeigt. Anzeige ab 0.4.1 in HA-Zeitzone, gespeicherte Zeiten UTC; tatsächliche
  Ausführung kann bis zum nächsten Prüfzyklus später erfolgen. Der Einmaltest
  kann früher fällig sein, muss aber sichere Voraussetzungen erfüllen.
- Eine Messung "Aktiv / Idle" nach dem Test beweist nicht, ob die HDD davor
  schlief oder erst durch die Power-Abfrage geweckt wurde. Bei beobachtetem
  Wiederanlaufen möglichst die Uhrzeit notieren (Geräusch/Vibration oder
  Leistungsmessung), nicht sofort aktiv abfragen. Die Ruhephase verhindert
  nur NCC-ATA-/SMART-Aufrufe an die Backup-HDD, nicht externe Host-Kommandos
  oder die unabhängige Kapazitätsmessung.

## Neue Diagnose und Start-Zeitsteuerung in 0.3.5

NCC 0.3.4 konnte beim Vergleich zweier leicht unterschiedlicher monotonic-Werte
die initial fällige SMART-Abfrage immer wieder verschieben. 0.3.5 behebt dies.
Die erste abgesicherte SMART-/Power-Abfrage ist nach bestätigtem Mount sofort
fällig. Bei schlafender HDD werden weitere SMART-Befehle übersprungen; der
Timer wartet wie bisher auf einen aktiven und frisch unauffälligen SMART-Zustand.
Normale Intervalle, Ruhephase und Fehler-Abbrüche bleiben unverändert.

Für den regulären Hardwaretest zuerst die Testnummer auf 0 lassen, SMART aktiv
und bei bereits bestätigter Timer-Konfiguration den Timer beibehalten; Start
und Mount können insbesondere eine schlafende HDD aufwecken. Prüfen, ob ein
ATA-START/ENDE für jede Rolle protokolliert wird, ob der Timer nur bei gesundem
aktivem Laufwerk bestätigt wird und die Anzeige des nächsten ATA-Termins
plausibel ist. Keine SMART-Abfragen per Browser auslösen; passive Abtastung alle
5 min ist kein zusätzlicher ATA-Zugriff.

In der Administration erscheinen die udev-Eigenschaften des physischen
Laufwerks (ID_ATA und ID_ATA_SMART_ACCESS) und SCSI-Anforderungen außerhalb
eigener ATA-Befehle. Zwei getrennte beobachtete Anforderungsfenster innerhalb
von 2 h, mit mindestens 60 s Abstand, ergeben einen Hinweis auf mögliche
Fremdzugriffe. Während eines NCC-ATA-Fensters erfasste Kommandos werden nicht
als fremd eingestuft, da auch parallele Aktivität enthalten sein kann.
Nur neue Anforderungen zählen zur Warnung (nicht bloße Abschlüsse/Fehler).
Fehlende oder zurückgesetzte Zähler verwerfen die aktuelle Beobachtungsbasis.
Auch NCC-Mount-/Kapazitätsmessungen können außerhalb der ATA-Fenster auftauchen.
Kein Prozessname, kein exakter Periodizitäts- oder Standby-Nachweis. Diese
Details erscheinen ausschließlich im Adminstatus und in der Diagnose.

### HAOS-Fremdzugriffe (nur manuelle Hostdiagnose)

Im Test mit HAOS 19.0 / UDisks2 2.10.1 wurden regelmäßige externe
SMART-/ATA-Abfragen mit Kernel-Trace bei beendetem NCC erfasst.
Eine temporäre, nur für die eindeutig identifizierte Test-Backup-HDD passende
udev-Regel mit ID_ATA=0 verhinderte im Vergleichstest die beobachteten UDisks2-
Kommandos; die HDD wurde danach in Ruhe beobachtet. Dies ist ein gezielter
versions-/systemabhängiger Workaround, keine generelle UDisks-Garantie.
ID_ATA=0 blendet die ATA-basierte Verwaltung für Programme aus, die sich auf
diese Eigenschaft stützen; Firmware-SMART bleibt unverändert. NCC selbst nutzt
die USB-Topologie, EXT4-UUID, Kernel-DISKSEQ und expliziten SAT-Modus und
ignoriert dieses Merkmal bei der Geräteauswahl. Vor dauerhaften Hostregeln
weitere Hardwaretests, Backup und Rollback prüfen. Nur die bestätigten
NAS-HDDs betreffen, nie die HAOS-Systemplatte. Eine nur unter /run/udev/rules.d
angelegte Testregel verschwindet beim Neustart. NCC setzt, importiert oder
entfernt keine udev-Regeln und deaktiviert keine HAOS-Dienste. Eine angezeigte
Eigenschaft allein beweist nicht, dass andere Programme keine HDD-Zugriffe
auslösen. Eine Host-SSH-Diagnose erfordert separate Admin-Autorisierung und
soll nach Abschluss wieder geschlossen werden.

## Optionen

| Option | Zweck | Standard |
|---|---|---|
| source_uuid / backup_uuid | EXT4-Dateisystem-UUIDs der beiden physisch getrennten HDDs | bisherige Werte |
| source_device / backup_device | jeweils explizit ausgewähltes Blockgerät | bisherige Auswahl |
| mount_enabled | aktivierter Nur-Lese-Mount-Test | false bei Neuinstallation |
| scan_interval_minutes | passive Kernel-/udev- und Mount-Identitätsprüfung | 30 min |
| capacity_interval_hours | Speicherplatzmessung bei Start und anschließend | 24 h |
| smart_enabled | SMART- und Energiezustands-Überwachung zusammen | true bei bestätigten Mounts |
| smart_interval_hours | vollständige SMART-Messung, initial und bei aktiver HDD erneut fällig | 24 h |
| source_power_interval_minutes | normale Power-Abfrage der Produktiv-HDD | 1440 min |
| backup_power_interval_minutes | normale Power-Abfrage der Backup-HDD | 1440 min |
| passive_io_interval_minutes | nur Block-I/O- und verfügbare SCSI-Kernel-Zähler | 5 min |
| backup_standby_hold_hours | Abfragesperre nach einmaligem Test (1–24 h) | 12 h |
| standby_timer_enabled | optionaler ATA-Firmwarebefehl zum Einstellen des Timers | false |
| standby_minutes | Inaktivitätszeit des ATA-Timers | 30 min |
| backup_standby_test_id | Einmaliger Backup-Standby-Test (0 = aus; 1–9999 = unbenutzte ID) | 0 |
| public_status_enabled | optionaler Benutzerstatus im LAN | false |

Zulässige Standby-Zeit: 1–20 Minuten oder 30–330 Minuten in 30-Minuten-Schritten.
Die ATA-Kodierung erlaubt nicht jede beliebige Minutenzahl. Eine ungültige Konfiguration
wird fail-closed abgewiesen. Die erste vollständige SMART-Abfrage folgt nach bestätigtem
Mount. Danach werden die getrennten Power- sowie SMART-Intervalle je Rolle berücksichtigt.
Eine fällige SMART-Abfrage enthält die Power-Prüfung; dadurch entstehen nicht zwei
Kommandos im selben Prüfzyklus. Im Standby wird die Messung übersprungen; erneuter
Versuch erst zum nächsten regulären Power- oder SMART-Fenster.
Das alte gemeinsame Feld power_interval_minutes wird nicht mehr verwendet; nach
Update die neuen Felder kontrollieren (je 1440 min als Standard statt 120 min).
Ausbleibende Messungen werden nach spätestens zwei SMART-Intervallen als veraltet
gekennzeichnet. Bei Power-Abfragefehler/fehlender Power-Mode-Unterstützung werden
weitere ATA-Abfragen für das betroffene Laufwerk bis zum Neustart ausgesetzt.
Ein Timeout stoppt den gesamten SMART-Prozess.

Standby-Timer und SMART-Überwachung sind bewusst getrennte Entscheidungen. Der Timer
ist eine **Firmware-Einstellung**, nicht ein Dateisystemschreibzugriff; sein ACK ist kein
Rücklese-Nachweis. Auch das Ausschalten in NCC setzt einen früher gesetzten Timer nicht
automatisch zurück. USB-SATA-Bridge oder Laufwerksfirmware können den Wert ignorieren,
nach Neustart verlieren oder ihr eigenes Energiemanagement einsetzen. NCC erzwingt standardmäßig kein sofortiges Spindown und deaktiviert weder
SMART noch aktiviert es Selbsttests. Der direkte Backup-Standby-Test ist
ein separat opt-in und nur einmalig je unbenutzter Testnummer zulässig.

## Status und Messwerte

- „Aktiv / Idle“ und „Standby“ beschreiben die zuletzt bestätigte ATA-Abfrage, nicht
  eine live überwachte Spindeldrehzahl. „Unbekannt“ ist nicht gesund.
- SMART-Selbstbewertung und standardisierte Zähler werden getrennt angezeigt.
  Ersetzte Sektoren ergeben eine Warnung, schwebende/nicht korrigierbare Sektoren
  oder SMART-Selbstbewertungsfehler einen Fehlerstatus. Fehlende Zähler sind
  „Nicht gemessen“, nicht null. Die angezeigten Rohzähler können herstellerspezifisch
  sein; SMART kann einen zukünftigen HDD-Ausfall nicht zuverlässig ausschließen.
- Keine SMART-Selbsttests, kein Lesen aller Sektoren und keine Abfrage von Fehler-
  oder Selbsttestprotokollen; die Diagnose nutzt -H, -A und -i. Kein smartd-Dienst.
- SMART-Messzeit und Power-Messzeit getrennt; beim Überspringen im Standby bleibt
  die letzte bekannte Messung sichtbar. Diagnose enthält auch den letzten Versuch
  und bei Fehlern eine begrenzte Fehlermeldung. JSON-Zeitangaben in UTC, Anzeige in HA-Zeitzone.
- Nach Wechsel der Gerätegeneration oder nicht bestätigtem Mount werden die
  Hardwaremesswerte nicht als aktuell angezeigt. Keine automatische Neueinbindung.
- Der Benutzerstatus zeigt nur freigegebene Messwerte, keine UUIDs, seriellen IDs,
  Gerätepfade oder internen Fehlermeldungen.

## Rechte und Sicherheitsgrenzen

NCC 0.2.0 verwendete bereits SYS_ADMIN für isolierte Nur-Lese-Mounts. Seit 0.3.0 kommt
**SYS_RAWIO** für die ATA-Pass-through-Kommandos hinzu. Das ist eine mächtige Berechtigung und
ein bewusst begrenzter Testschritt, keine allgemeine Sicherheitsgarantie. Das gemeinsame
AppArmor-Profil erlaubt den fest installierten smartctl-Aufruf. Die Laufzeitprozesse werden
durch Capability- und Namespace-Trennung zusätzlich eingeschränkt:

- AppArmor im Enforcing-Modus bleibt Voraussetzung. Kein Vollzugriff, kein Host-Netz,
  keine Docker-API, keine HA-Konfigurationsfreigabe.
- Mount-Worker behält SYS_ADMIN und DAC_OVERRIDE, keine SYS_RAWIO. Private Mount- und
  Netzwerk-Namespaces, EXT4 mit ro,noload,nosuid,nodev,noexec. Schutz vor versehentlich
  befülltem Ersatzordner, Geräte-/Mount-Identitätsprüfung, kein RW-Fallback.
- SMART-Worker eigenes Netzwerk-Namespace, nach Einrichtung nur SYS_RAWIO und
  DAC_OVERRIDE; kein SYS_ADMIN mehr. Keine Listener, kein HTTP-Steuerkanal, kein Shell-
  Aufruf. Ausschließlich feste smartctl-Befehle und expliziter SAT-Typ, nur wenn beide
  Mounts bestätigt sind. Geräteauswahl, UUID, physische Identität und Kernel-DISKSEQ
  werden erneut geprüft, direktes O_RDONLY-Öffnen mit Generationstest vor und nach
  jedem Kommando; auch die Paarzuordnung wird erneut geprüft. Geringes Kernel-Hotplug-
  Rennen bleibt grundsätzlich möglich. Für ATA-Pass-through ist O_RDONLY allein
  keine Garantie gegen beliebige Firmwarebefehle; deshalb keine freien Argumente.
- PID 1 entfernt beide mächtigen Capabilities vor dem Web-Prozessstart, der auf UID 10001
  wechselt und keine Capabilities behält. Alle diese Prozesse setzen no_new_privs.
- Nur root-geschützte, flüchtige JSON-Caches unter /run/ncc/ als Datenkanal zu HTTP.
  Browser und „Geräte neu erkennen“ führen keine SMART- oder Standby-Kommandos aus.
- smartctl >=7.3 erforderlich, feste Abfrage -d sat -n standby,196,197 verhindert
  laut smartctl-Dokumentation weitere SMART-Kommandos bei erkanntem Standby oder
  fehlender Power-Mode-Unterstützung. Die Abfrage selbst, Geräteöffnung und USB-Bridge
  können trotzdem ein Aufwachen verursachen. Dies kann Software nicht für jede Bridge
  ausschließen. Deshalb lange Intervalle und kein ungeschützter Fallback.
- Mount und Kapazitätsmessung beim Start können beide HDDs aufwecken. Die tägliche
  Kapazitätsmessung ist weiterhin unabhängig von SMART; auch Betriebssystem,
  HDD-Firmware und externe Zugriffe können ihr Aufwachen beeinflussen.

**Keine produktive Schreibfreigabe:** SMB, FTP, Kopieren, Backup, aktive Dateidienst-
Schreibsperre und automatische Home-Assistant-Benachrichtigungen folgen erst nach
Hardwaretests. Die spätere Schreibsperre muss echte Clients und bereits geöffnete
Schreib-Handles absichern, nicht nur den Status anzeigen.

## Fehlerbehandlung

Wenn SMART „nicht unterstützt“ oder „nicht bestätigt“ meldet, die integrierte Diagnose
herunterladen. Bei Installationsfehler zusätzlich Supervisor-Log senden. Keine
Schutzmodus-Abschaltung, keine manuellen Root-Befehle, kein Neuformatieren. Bei Bedarf
SMART deaktivieren, Timer auslassen und NCC im Nur-Lese-Modus weiter betreiben.
Die Firmware-Timer-Einstellung wird durch Deaktivieren nicht zurückgesetzt.
Ein Neustart nach Behebung prüft die Geräte erneut.

## Benutzerstatus (optional, lokal)

In den Optionen public_status_enabled aktivieren und im Bereich Netzwerk
Port 8098/tcp einem freien Hostport zuweisen, z. B. 8098. Neustarten.
http://<HA-IP>:8098/ (die echte HA-IP, nicht 0.0.0.0) zeigt den getrennten Benutzerstatus;
 /status.txt und /api/status liefern Text/JSON. Nur LAN, kein öffentlicher Zugriff
oder Router-Portweiterleitung. Adminseite nur über den HA-Ingress.

## Lokale Simulation und Tests

Ohne Installation: vorschau/mount.html öffnen. Alle Werte sind fiktiv.
Alternativ Python 3.10+ auf Mac/Linux, im entpackten Ordner ncc:
```bash
python3 app/main.py --demo --scenario mount
python3 -m unittest discover -s tests -v
```
Administration http://127.0.0.1:8099/; Benutzer http://127.0.0.1:8098/.
Simulation bindet nur localhost und greift nicht auf Festplatten zu.

245 automatisierte Tests unter Python 3.12 prüfen zusätzlich die korrigierte Startfälligkeit,
die getrennten SCSI-Zeitfenster, passive udev-Diagnose sowie den Einmaltest,
seine dauerhafte Beanspruchung, die I/O- und SMART-Schutzbedingungen,
den ausbleibenden Wiederholungsversuch und das Beobachtungsfenster sowie die passive
Kernelstatistik, Gerätegeneration, Messbasis, Zählerreset, fehlende Messungen,
Flush/I/O-Aktivität, unveränderte ATA-Intervalle und Admin-Datenabgrenzung.
Die SMART-Korrektur aus 0.3.1 wurde am Raspberry Pi bestätigt. Die passive Diagnose aus 0.3.2 wurde auf HAOS/ARM64 durch einen neunstündigen
Test ohne beobachtete Block-I/O bestätigt. UDisks2-Fremdzugriffe wurden mit der
Host-Trace-Diagnose nachgewiesen; 0.3.5 ist auf HAOS/ARM64 noch zu testen. Der direkte Standby-Befehl und die
Markerberechtigung sind auf echter Hardware noch nicht getestet. Der lokale Test
verwendet simulierte Laufwerke, keinen realen smartctl-Aufruf und keine
Container-Hardware. Keine externe Sicherheitsprüfung.

## Referenzen

- https://manpages.debian.org/bookworm-backports/smartmontools/smartctl.8.en.html
- https://github.com/smartmontools/smartmontools/blob/master/smartmontools/ataprint.cpp
- https://contributors.home-assistant.io/apps/reference/configuration/
- https://contributors.home-assistant.io/apps/guides/hardware/
- https://docs.kernel.org/admin-guide/ext4.html

- https://docs.kernel.org/block/stat.html
