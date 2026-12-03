#!/bin/sh
# Öffnet nach der Anmeldung am Master die Leitstelle im Browser, sobald der Dienst antwortet.
until curl -sf -o /dev/null --max-time 3 http://localhost:8080/; do sleep 2; done
exec firefox --new-window http://localhost:8080/
