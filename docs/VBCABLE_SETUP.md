# Guia de Configuração: VB-Cable + Teams/Meet

## O que é o VB-Cable?

O VB-Cable é um driver de **cabo de áudio virtual** para Windows. Ele cria um par de dispositivos:
- **CABLE Input** → O que você "toca" aqui aparece no CABLE Output.
- **CABLE Output** → Funciona como um microfone virtual para outros aplicativos.

O nosso middleware envia o áudio **em Inglês** para o `CABLE Input`.
O Teams/Meet vai capturar esse áudio através do `CABLE Output` (como se fosse um microfone).

---

## Passo 1: Instalar o VB-Cable

1. Acesse: https://vb-audio.com/Cable/
2. Baixe o arquivo **VBCABLE_Driver_Pack45.zip** (gratuito).
3. Extraia o ZIP.
4. Clique com o botão direito em **VBCABLE_Setup_x64.exe** → **Executar como Administrador**.
5. Clique em **Install Driver**.
6. Reinicie o computador quando solicitado.

---

## Passo 2: Verificar a Instalação

Após reiniciar:

1. Abra **Painel de Controle → Som**.
2. Na aba **Reprodução**, você deve ver: `CABLE Input (VB-Audio Virtual Cable)`.
3. Na aba **Gravação**, você deve ver: `CABLE Output (VB-Audio Virtual Cable)`.

Se aparecerem, a instalação foi bem-sucedida. ✅

---

## Passo 3: Configurar o Microsoft Teams

1. No Teams, clique na sua foto de perfil → **Configurações → Dispositivos**.
2. Em **Microfone**, selecione: `CABLE Output (VB-Audio Virtual Cable)`.
3. **NÃO altere** o campo "Alto-falante/Fone" — mantenha seu headset para continuar ouvindo normalmente.

> ⚠️ **Importante:** Somente altere o **Microfone** no Teams para o CABLE Output.  
> Seu headset real continuará sendo o seu dispositivo de escuta.

---

## Passo 4: Configurar o Google Meet

1. Durante uma reunião, clique nos **3 pontos (⋮)** → **Configurações**.
2. Em **Áudio → Microfone**, selecione: `CABLE Output (VB-Audio Virtual Cable)`.

---

## Passo 5: Configurar o `.env` do middleware

Copie o arquivo `.env.example` para `.env` e edite:

```
GEMINI_API_KEY=sua_chave_aqui
MIC_NAME=          ← Trecho do nome do seu headset/microfone físico
CABLE_NAME=CABLE Input
```

Para descobrir o nome exato dos seus dispositivos, rode:

```powershell
.\venv\Scripts\Activate.ps1
python -c "from audio_utils import list_devices; list_devices()"
```

---

## Passo 6: Executar o Middleware

```powershell
# Ativar o ambiente virtual
.\venv\Scripts\Activate.ps1

# Iniciar o tradutor
python main.py
```

Você verá a lista de dispositivos detectados e a mensagem:

```
🎙️  Tradução simultânea ativa. Fale em Português. Ctrl+C para parar.
```

---

## Troubleshooting

| Problema | Solução |
|---|---|
| `CABLE Input` não aparece na lista de dispositivos | Reinstale o VB-Cable como Administrador e reinicie o PC |
| Áudio com clicks/pops no Teams | Aumente `HANGTIME_S` para 3.0 no `.env` |
| Teams não capta o áudio | Certifique-se de que o Microfone no Teams está em `CABLE Output`, não `CABLE Input` |
| Latência muito alta | Verifique a qualidade da conexão de internet (recomenda-se cabo ethernet) |
| Sem tradução mesmo falando | Ative `DEBUG_VAD=1` no `.env` para ver os estados do VAD em tempo real |

---

## Fluxo de Áudio (Resumo Visual)

```
[Seu Microfone Físico]
        ↓
  [Middleware Python]
   ↓              ↑
[Silero VAD]   [  Gemini Live API  ]
   ↓              ↑       ↓
[Fila de Envio] → [wss://] → [Fila de Saída]
                                    ↓
                             [CABLE Input]
                                    ↓
                            [CABLE Output]
                                    ↓
                        [Teams/Meet → Participantes]
                        (ouvem você em Inglês 🇬🇧)
```
