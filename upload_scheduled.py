#!/usr/bin/env python3
"""
AutoShorts AI — Upload agendado: 2 vídeos por dia.
Envia 2 vídeos, e agenda os próximos para o dia seguinte via cron.

Uso:
    python upload_scheduled.py              # Envia os próximos 2 vídeos
    python upload_scheduled.py --setup-cron  # Configura o cron automático
    python upload_scheduled.py --status      # Mostra o progresso
"""

import os
import sys
import json
import time
import argparse
import subprocess
from datetime import datetime

# Adiciona o diretório do projeto ao path
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PROJECT_DIR)

from modules.publisher import (YouTubeUploader, HISTORY_FILE, load_history,
                               load_sidecar, uploaded_filenames)
from modules.metadata_generator import generate_metadata, load_metadata
from modules.brain import gemini_enabled

VIDEO_DIR = os.path.join(PROJECT_DIR, "assets", "final")
METADATA_FILE = os.path.join(VIDEO_DIR, "metadata_review.json")
SCHEDULE_LOG = os.path.join(PROJECT_DIR, "upload_schedule.log")
VIDEOS_PER_DAY = 2
DELAY_BETWEEN_UPLOADS = 120  # 2 minutos entre cada vídeo


def log(msg):
    """Loga com timestamp no console e no arquivo de log."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {msg}"
    print(line)
    with open(SCHEDULE_LOG, 'a', encoding='utf-8') as f:
        f.write(line + "\n")


def get_pending_videos():
    """Retorna lista de vídeos ainda não enviados."""
    if not os.path.exists(VIDEO_DIR):
        return []

    all_videos = sorted([f for f in os.listdir(VIDEO_DIR) if f.lower().endswith('.mp4')])
    uploaded = uploaded_filenames()
    return [v for v in all_videos if v not in uploaded]


def metadata_for(video):
    """
    Metadata for one video, best source first:
    1. the sidecar main.py wrote at render time (knows the real topic and script),
    2. a hand-edited entry in metadata_review.json,
    3. Gemini guessing from the filename (older videos only, with USE_GEMINI=1).
    Returns None when there is none.
    """
    sidecar = load_sidecar(os.path.join(VIDEO_DIR, video))
    if sidecar and sidecar.get("metadata", {}).get("title"):
        return sidecar["metadata"]

    if os.path.exists(METADATA_FILE):
        for meta in load_metadata(METADATA_FILE):
            if meta.get('filename') == video:
                return meta

    if not gemini_enabled():
        return None
    log(f"🤖 No saved metadata for {video} — generating from the filename...")
    return generate_metadata(video)


def upload_batch(count=VIDEOS_PER_DAY, privacy='public'):
    """Envia os próximos N vídeos."""
    pending = get_pending_videos()

    if not pending:
        log("✅ Todos os vídeos já foram enviados! Nada a fazer.")
        return 0

    batch = pending[:count]
    log(f"📤 Enviando {len(batch)} de {len(pending)} vídeos pendentes...")

    try:
        uploader = YouTubeUploader()
    except RuntimeError as e:
        log(f"❌ {e}")
        return 1

    success = 0

    for i, video in enumerate(batch, 1):
        video_path = os.path.join(VIDEO_DIR, video)
        meta = metadata_for(video)
        if not meta:
            log(f"⏭️ Skipping {video}: no saved title (no .json sidecar or metadata_review.json "
                "entry), and Gemini is off. Have Claude write its metadata in a session.")
            continue

        log(f"\n{'═' * 50}")
        log(f"📤 Upload {i}/{len(batch)}: {video}")
        log(f"📝 Título: {meta.get('title')}")
        log(f"🏷️  Tags: {', '.join(meta.get('tags', [])[:8])}...")

        result = uploader.upload(
            video_path,
            title=meta.get('title'),
            description=meta.get('description', ''),
            tags=meta.get('tags', []),
            privacy_status=privacy,
            language=meta.get('language') or 'en',
        )
        if result:
            success += 1
            log(f"🎉 Enviado! {result['url']}")
        else:
            log(f"❌ Falha: {video}")

        # Delay entre uploads
        if i < len(batch):
            log(f"⏳ Aguardando {DELAY_BETWEEN_UPLOADS}s...")
            time.sleep(DELAY_BETWEEN_UPLOADS)

    # Resumo
    remaining = len(pending) - success
    log(f"\n{'═' * 50}")
    log(f"📊 Resultado: {success}/{len(batch)} enviados hoje")
    log(f"📦 Restantes: {remaining} vídeos")

    if remaining > 0:
        days_left = (remaining + VIDEOS_PER_DAY - 1) // VIDEOS_PER_DAY
        log(f"📅 Previsão: mais {days_left} dia(s) para completar")

    return 0 if success == len(batch) else 1


def show_status():
    """Mostra o progresso geral."""
    all_videos = sorted([f for f in os.listdir(VIDEO_DIR) if f.lower().endswith('.mp4')]) if os.path.exists(VIDEO_DIR) else []
    history = load_history()
    pending = get_pending_videos()

    print()
    print("═" * 50)
    print("  📊 STATUS DO UPLOAD AGENDADO")
    print("═" * 50)
    print(f"  Total de vídeos:    {len(all_videos)}")
    print(f"  ✅ Enviados:        {len(history)}")
    print(f"  ⏳ Pendentes:       {len(pending)}")
    print(f"  📅 Ritmo:           {VIDEOS_PER_DAY}/dia")

    if pending:
        days_left = (len(pending) + VIDEOS_PER_DAY - 1) // VIDEOS_PER_DAY
        print(f"  🏁 Conclusão em:    ~{days_left} dia(s)")

    if history:
        print(f"\n  📋 Últimos enviados:")
        for entry in history[-4:]:
            if isinstance(entry, dict):
                print(f"     • {entry.get('title', 'N/A')}")
                print(f"       {entry.get('url', 'N/A')} ({entry.get('uploaded_at', '')})")

    if pending:
        print(f"\n  ⏭️  Próximos na fila:")
        for v in pending[:VIDEOS_PER_DAY]:
            print(f"     • {v}")

    print()
    print("═" * 50)


def setup_cron():
    """Configura cron para rodar 2 vídeos por dia às 10h."""
    cron_cmd = f"0 10 * * * cd {PROJECT_DIR} && /usr/bin/python3 {PROJECT_DIR}/upload_scheduled.py >> {SCHEDULE_LOG} 2>&1"

    # Verifica se já existe
    result = subprocess.run(['crontab', '-l'], capture_output=True, text=True)
    existing = result.stdout if result.returncode == 0 else ""

    if 'upload_scheduled.py' in existing:
        print("⚠️  Cron já configurado! Entrada existente:")
        for line in existing.split('\n'):
            if 'upload_scheduled' in line:
                print(f"   {line}")
        return

    # Adiciona novo cron
    new_crontab = existing.rstrip() + "\n" + cron_cmd + "\n"
    process = subprocess.run(['crontab', '-'], input=new_crontab, capture_output=True, text=True)

    if process.returncode == 0:
        print("✅ Cron configurado com sucesso!")
        print(f"   📅 Rodará todo dia às 10:00")
        print(f"   📤 Enviará {VIDEOS_PER_DAY} vídeos por execução")
        print(f"   📝 Log em: {SCHEDULE_LOG}")
    else:
        print(f"❌ Erro ao configurar cron: {process.stderr}")


def main():
    parser = argparse.ArgumentParser(description="Upload agendado de YouTube Shorts (2/dia)")
    parser.add_argument("--setup-cron", action="store_true", help="Configurar cron automático (todo dia 10h)")
    parser.add_argument("--status", action="store_true", help="Mostrar progresso dos uploads")
    parser.add_argument("--count", type=int, default=VIDEOS_PER_DAY, help=f"Quantos vídeos enviar agora (padrão: {VIDEOS_PER_DAY})")
    parser.add_argument("--privacy", choices=("public", "unlisted", "private"), default="public",
                        help="Privacidade dos vídeos (padrão: public)")

    args = parser.parse_args()

    if args.status:
        show_status()
        return 0

    if args.setup_cron:
        setup_cron()
        return 0

    log("\n🎬 AutoShorts AI — Upload Agendado")
    log(f"📅 Meta: {args.count} vídeos por execução\n")
    return upload_batch(args.count, args.privacy)


if __name__ == "__main__":
    sys.exit(main())
