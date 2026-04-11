# disc.music

Controlador web para um bot de musica no Discord, com interface web, lista de musicas e controle de volume.

## Visao geral

O projeto inicia dois processos (web e bot) em paralelo:

- `disc_music.app`: servidor Flask + Socket.IO.
- `disc_music.bot`: bot do Discord + reproducao sob demanda.
- `disc_music.runner`: orquestra os dois processos e cuida de encerramento limpo.

<img width="1904" height="937" alt="image" src="https://github.com/user-attachments/assets/361ae954-7df8-4ec5-a210-1afb7598ab03" />

## Estrutura de pastas

```
.
├─ src/
│  └─ disc_music/
│     ├─ app.py
│     ├─ bot.py
│     ├─ routes.py
│     ├─ runner.py
│     └─ web/
│        ├─ static/
│        └─ templates/
├─ scripts/
│  ├─ bootstrap.py
│  ├─ run.bat
│  ├─ run.ps1
│  └─ run.sh
├─ pyproject.toml
└─ README.md
```

## Requisitos

- Python 3.11+
- Poetry
- FFmpeg no PATH (necessario para audio)

## Instalacao rapida (cross-platform)

1) Instale o Poetry

- https://python-poetry.org/docs/#installation

2) Copie o exemplo de ambiente

Windows:
```
copy .env.example .env
```

Linux/macOS:
```
cp .env.example .env
```

3) Inicie com um clique

- Windows (PowerShell): `scripts\\run.ps1`
- Linux/macOS: `scripts/run.sh` (talvez precise `chmod +x scripts/run.sh`)

Os scripts rodam o bootstrap com checagem de dependencias e atualizacao automatica.

## Usando Makefile (opcional)

```
make setup
make run
```

## Variaveis de ambiente (.env)

- `DISC_MUSIC_HOST` (default: 127.0.0.1)
- `DISC_MUSIC_PORT` (default: 5000)
- `DISC_MUSIC_BOT_TOKEN` (opcional, preenche no formulario)
- `DISC_MUSIC_VOICE_CHANNEL_ID` (opcional, preenche no formulario)
- `DISC_MUSIC_CACHE_DIR` (default: ./cache)
- `DISC_MUSIC_UPDATE` (default: 1; use 0 para desativar update automatico)

## Fluxo de funcionamento do bot

1) O servidor web sobe em `DISC_MUSIC_HOST:DISC_MUSIC_PORT`.
2) A interface envia comandos via Socket.IO.
3) O bot conecta ao canal de voz informado e toca apenas quando voce clicar ▶ em uma musica da lista.
4) O repeat (loop) repete a musica atual; ao terminar sem repeat, a reproducao para.

## Troubleshooting

- FFmpeg nao encontrado: instale e garanta que `ffmpeg` esta no PATH.
- Poetry nao encontrado: instale e reabra o terminal.
- Porta ocupada: altere `DISC_MUSIC_PORT` no .env.

## Desenvolvimento

```
poetry install
poetry run python -m disc_music.runner
```
