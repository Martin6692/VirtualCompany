# VirtualCompany – Virtuelle Welt-Simulation

Eine lokale virtuelle Welt auf einem eigenen Rechnernetz: KI-Chef-Agenten leiten Firmen, regelbasierte Bürger leben in Städten, und alles hängt an Wirtschaft und Bedürfnissen. Ein Projekt zum Staunen und Zuschauen, kein Produktivsystem.

## Aufbau (geplant)

- **Master-PC:** Router und Leitstelle – Message-Broker, Markt, Ledger, Welt-Engine, Dashboard.
- **Client-PCs:** je eine Firma mit Chef- und Mitarbeiter-Agenten (lokales Modell über Ollama).
- **Stadt-PC:** simuliert drei Städte mit regelbasierten Bürgern.

Details stehen in [docs/HANDOFF.md](docs/HANDOFF.md).

## Dokumentation

1. [Master-PC installieren](docs/01-master-installation.md) – gewählter Weg: [per VM am Windows-PC](docs/01a-installation-per-vm.md)
2. [Master-Software](docs/02-master-software.md) – Aufbau, Nachrichten, lokal testen, Installation
3. [Netzwerk-Boot der Clients](docs/03-netzwerk-boot.md) – LTSP, eigenes Client-Netz, Werkbank-VMs

## Stand

- Master-Software (Ledger, Markt, Produktion, Ereignisse, Leitstelle) steht und ist getestet. Demo-Knoten lassen die Welt schon laufen.
- Der Master (Ubuntu 26.04.1) läuft vorerst als VM auf einer Werkbank (Proxmox-Server oder Laptop), direkt auf der späteren Master-SSD. Dienst `virtualcompany-master` und Redis laufen, Leitstelle auf Port 8080.
- Netzwerk-Boot der Clients (LTSP) funktioniert, getestet mit einer Client-VM ohne Platte: [docs/03-netzwerk-boot.md](docs/03-netzwerk-boot.md).
- Als Nächstes: echte Master-Hardware mit zweiter Netzwerkkarte, Client-PCs booten lassen und Hardware erfassen, dann die echten Firmen- und Stadt-Knoten.
