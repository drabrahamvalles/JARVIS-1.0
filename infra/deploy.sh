#!/bin/sh
set -eu

project="${1:-<PROYECTO>}"
service_account="${2:-<CUENTA_DE_SERVICIO>}"

if [ "$#" -ne 2 ] || [ "$project" = '<PROYECTO>' ] || [ "$service_account" = '<CUENTA_DE_SERVICIO>' ]; then
    printf 'Ejecuta %s con el ID del proyecto y el correo de la cuenta de servicio.\n' "$0" >&2
    exit 2
fi

cd "$(dirname "$0")/.."

secrets="OPENAI_API_KEY=OPENAI_API_KEY:latest,JARVIS_TOKEN=JARVIS_TOKEN:latest"
# Los calendarios compartidos con la cuenta de servicio son opcionales (fase 4.2).
if gcloud secrets describe JARVIS_CALENDARIOS --project="$project" >/dev/null 2>&1; then
    secrets="$secrets,JARVIS_CALENDARIOS=JARVIS_CALENDARIOS:latest"
fi
# WHOOP (fase 5) es opcional.
if gcloud secrets describe JARVIS_WHOOP --project="$project" >/dev/null 2>&1; then
    secrets="$secrets,JARVIS_WHOOP=JARVIS_WHOOP:latest"
fi
# El token de Gmail (leer y enviar con confirmación) es opcional (fase 4.3).
if gcloud secrets describe JARVIS_GMAIL --project="$project" >/dev/null 2>&1; then
    secrets="$secrets,JARVIS_GMAIL=JARVIS_GMAIL:latest"
fi

env_vars="HOST=0.0.0.0"
# Su correo de iCloud para los avisos de voz (opcional). Se toma de la variable del mismo
# nombre o de la línea AVISOS_CORREO= del archivo .env de esta Mac; nunca se imprime.
avisos_correo="${AVISOS_CORREO:-}"
if [ -z "$avisos_correo" ] && [ -f .env ]; then
    avisos_correo="$(sed -n 's/^AVISOS_CORREO=//p' .env | tail -n 1 | tr -d ' "\r')"
fi
if [ -n "$avisos_correo" ]; then
    case "$avisos_correo" in
        *,* | *@*@* | *[!A-Za-z0-9._%+@-]*) printf 'AVISOS_CORREO no parece un correo válido.\n' >&2; exit 2 ;;
        ?*@?*.?*) env_vars="$env_vars,AVISOS_CORREO=$avisos_correo" ;;
        *) printf 'AVISOS_CORREO no parece un correo válido.\n' >&2; exit 2 ;;
    esac
    printf 'Los avisos de voz irán al correo de AVISOS_CORREO.\n'
fi

gcloud run deploy jarvis \
    --source=. \
    --project="$project" \
    --region=us-central1 \
    --allow-unauthenticated \
    --min-instances=0 \
    --max-instances=1 \
    --cpu=1 \
    --memory=256Mi \
    --concurrency=80 \
    --timeout=300 \
    --execution-environment=gen1 \
    --cpu-throttling \
    --cpu-boost \
    --set-env-vars="$env_vars" \
    --set-secrets="$secrets" \
    --service-account="$service_account" \
    --quiet
