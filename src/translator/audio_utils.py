"""
audio_utils.py
==============
Camada de I/O de Áudio.

Responsável por:
- Listar todos os dispositivos de áudio disponíveis no sistema.
- Selecionar dinamicamente o microfone físico e o CABLE Input (VB-Cable).
- Fornecer configurações centralizadas de formato de áudio.

Formato de áudio padrão:
  - Sample Rate : 16.000 Hz  (suportado pelo Silero VAD e pela Gemini Live API)
  - Canais      : 1 (Mono)   (requisito do Silero VAD)
  - Dtype       : int16      (PCM 16-bit — formato nativo da API)
  - Blocksize   : 512 samples ≈ 32 ms por callback (janela do Silero VAD)
"""

import sounddevice as sd
import numpy as np
from typing import Optional

# ──────────────────────────────────────────────
#  Configurações Globais de Áudio
# ──────────────────────────────────────────────
SAMPLE_RATE: int = 16_000   # Hz
CHANNELS: int = 1           # Mono
DTYPE: str = "int16"        # PCM 16-bit
BLOCKSIZE: int = 512        # Samples por callback (~32 ms)


def list_devices() -> None:
    """Imprime todos os dispositivos de audio disponiveis no sistema."""
    print("\n" + "-" * 60)
    print("  DISPOSITIVOS DE AUDIO DISPONIVEIS")
    print("-" * 60)
    devices = sd.query_devices()
    for idx, dev in enumerate(devices):
        direction = []
        if dev["max_input_channels"] > 0:
            direction.append("INPUT")
        if dev["max_output_channels"] > 0:
            direction.append("OUTPUT")
        tag = "/".join(direction)
        print(f"  [{idx:>2}]  {tag:<12} {dev['name']}")
    print("-" * 60 + "\n")


def find_device(name_fragment: str, kind: str) -> Optional[int]:
    """
    Busca o índice de um dispositivo pelo nome (case-insensitive).

    Args:
        name_fragment : Trecho do nome do dispositivo a ser procurado.
        kind          : 'input' ou 'output'.

    Returns:
        Índice do dispositivo ou None se não encontrado.
    """
    devices = sd.query_devices()
    kind_key = "max_input_channels" if kind == "input" else "max_output_channels"
    # Se name_fragment for um número em string, converte e retorna o ID direto
    if name_fragment.isdigit():
        idx = int(name_fragment)
        if idx < len(devices) and devices[idx][kind_key] > 0:
            return idx

    for idx, dev in enumerate(devices):
        if name_fragment.lower() in dev["name"].lower() and dev[kind_key] > 0:
            return idx
    return None


def get_input_device(name_fragment: Optional[str] = None) -> int:
    """
    Retorna o índice do dispositivo de entrada.

    Se `name_fragment` for fornecido, tenta encontrar pelo nome.
    Caso contrário, retorna o dispositivo padrão do sistema.
    """
    if name_fragment:
        idx = find_device(name_fragment, "input")
        if idx is not None:
            print(f"[AUDIO] Microfone encontrado: [{idx}] '{sd.query_devices(idx)['name']}'")
            return idx
        print(f"[AUDIO] AVISO: Microfone '{name_fragment}' não encontrado. Usando padrão do sistema.")
    default = sd.default.device[0]
    print(f"[AUDIO] Microfone padrão: [{default}] '{sd.query_devices(default)['name']}'")
    return default


def get_output_device(name_fragment: Optional[str] = None) -> int:
    """
    Retorna o índice do dispositivo de saída (ex: CABLE Input do VB-Cable).

    Se `name_fragment` for fornecido, tenta encontrar pelo nome.
    Caso contrário, retorna o dispositivo padrão do sistema.
    """
    if name_fragment:
        idx = find_device(name_fragment, "output")
        if idx is not None:
            print(f"[AUDIO] Saída encontrada: [{idx}] '{sd.query_devices(idx)['name']}'")
            return idx
        print(f"[AUDIO] AVISO: Dispositivo de saída '{name_fragment}' não encontrado. Usando padrão.")
    default = sd.default.device[1]
    print(f"[AUDIO] Saída padrão: [{default}] '{sd.query_devices(default)['name']}'")
    return default


def validate_device(device_idx: int, kind: str) -> bool:
    """
    Verifica se um device_index é válido e suporta o formato de áudio configurado.

    Args:
        device_idx : Índice do dispositivo.
        kind       : 'input' ou 'output'.

    Returns:
        True se válido, False caso contrário.
    """
    try:
        sd.check_input_settings(
            device=device_idx,
            channels=CHANNELS,
            dtype=DTYPE,
            samplerate=SAMPLE_RATE,
        ) if kind == "input" else sd.check_output_settings(
            device=device_idx,
            channels=CHANNELS,
            dtype=DTYPE,
            samplerate=SAMPLE_RATE,
        )
        return True
    except sd.PortAudioError as e:
        print(f"[AUDIO] Erro de validação no dispositivo [{device_idx}]: {e}")
        return False
