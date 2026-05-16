# Contexto do projeto `cansu.py`

Última atualização em: 2026-05-16 07:32:06 -03

## Objetivo geral

`cansu.py` é um utilitário Python/TUI de engenharia, chamado informalmente de **CANsu** / **canivete suíço**, criado para facilitar consultas pontuais em carregadores veiculares remotos.

Ele não é um software comercial para cliente. É uma ferramenta de uso interno/de engenharia, pensada para crescer gradualmente conforme novas ações de diagnóstico forem surgindo.

O fluxo principal é:

```text
abrir cansu.py
  ↓
mostrar uma tela Textual com ações disponíveis
  ↓
usuário escolhe uma ação por tecla colorida ou por setas + Enter
  ↓
mostrar uma segunda tela Textual com carregadores disponíveis
  ↓
usuário escolhe o carregador
  ↓
encerrar a interface Textual
  ↓
executar o comando remoto via SSH
  ↓
mostrar a saída diretamente no terminal local
  ↓
terminar o programa
```

O programa roda **uma única ação por execução**. Depois do comando remoto terminar, o `cansu.py` também termina e volta ao terminal normal.

## Ambiente assumido

Máquina local:

- Linux/Ubuntu.
- Pode ser Linux nativo ou WSL no Windows.
- Python 3 disponível.
- Textual instalado no ambiente Python.
- Chave SSH já configurada para acesso aos carregadores.

Carregadores remotos:

- Usuário SSH: `admin`.
- Porta SSH: `5022`.
- Projeto remoto em: `$HOME/Projects/chargepoint`.
- Logs em: `/media/pendrive/log/YYYY-MM-DD/`.
- Python remoto usado por algumas ações: `python3.10`.

## Arquivo local de carregadores

O arquivo local chama-se:

```text
carregadores.dsv
```

Formato atual:

```text
custom_id; ip
```

Exemplo real:

```text
carrinho; 10.53.1.19
poli; 10.53.1.21
km3-1; 10.53.1.41
himix14; 10.53.1.53
```

Decisões implementadas:

- Separador: `;`.
- Aceitar espaços ao redor dos campos.
- Aceitar linhas vazias.
- Aceitar comentários iniciados com `#`.
- O arquivo já existe e é usado por outras aplicações; evitar alterar o formato sem necessidade.

## SSH

O acesso SSH foi ajustado após testes práticos.

A chave usada por padrão é:

```text
~/.ssh/id_ed25519_cp
```

Esse detalhe veio de outro utilitário funcional (`themall8.py`), que usa `asyncssh` com:

```python
SSH_KEY_PATH = Path.home() / ".ssh" / "id_ed25519_cp"
client_keys=[str(SSH_KEY_PATH)]
```

No `cansu.py`, a execução é feita via binário `ssh`, não `asyncssh`, porque a saída deve aparecer naturalmente no terminal local, inclusive para comandos que usam `less`.

Opções SSH validadas:

```bash
ssh -tt \
  -o BatchMode=yes \
  -o PreferredAuthentications=publickey \
  -o IdentityAgent=none \
  -p 5022 \
  -i ~/.ssh/id_ed25519_cp \
  -o IdentitiesOnly=yes \
  admin@IP \
  'COMANDO_REMOTO'
```

Motivos das opções importantes:

- `-tt`: força TTY remoto. Útil para ações que usam `less`.
- `BatchMode=yes`: evita prompt de senha interativo se a chave falhar.
- `PreferredAuthentications=publickey`: prioriza chave pública.
- `IdentityAgent=none`: evita erro do tipo `agent refused operation`.
- `-i ~/.ssh/id_ed25519_cp`: usa explicitamente a chave correta.
- `IdentitiesOnly=yes`: força o SSH a usar a identidade indicada.

Problema já encontrado e resolvido:

```text
sign_and_send_pubkey: signing failed for ED25519 ... from agent: agent refused operation
```

Solução:

```bash
-o IdentityAgent=none
```

Outro problema já encontrado:

```text
WARNING: UNPROTECTED PRIVATE KEY FILE!
Permissions 0664 for '/home/xezi/.ssh/id_ed25519_cp' are too open.
This private key will be ignored.
```

Solução local:

```bash
chmod 700 ~/.ssh
chmod 600 ~/.ssh/id_ed25519_cp
chmod 644 ~/.ssh/id_ed25519_cp.pub
```

Teste manual que validou o SSH:

```bash
ssh -tt -o BatchMode=yes -o PreferredAuthentications=publickey -o IdentityAgent=none \
  -p 5022 -i ~/.ssh/id_ed25519_cp -o IdentitiesOnly=yes \
  admin@10.53.1.21 true
```

Resultado esperado:

```text
Connection to 10.53.1.21 closed.
```

Aviso observado, mas não tratado no código:

```text
WARNING: connection is not using a post-quantum key exchange algorithm.
```

Esse aviso vem do OpenSSH local. Por enquanto foi decidido não ocultar, pois mensagens SSH podem ser úteis para diagnóstico.

## Textual e desenho da interface

O desenho original previa duas telas Textual separadas, usando `push_screen` / `push_screen_wait`. Isso gerou repetidamente o erro:

```text
NoActiveWorker: push_screen must be run from a worker when `wait_for_dismiss` is True
```

A solução adotada foi **não usar navegação por `Screen`**. O app usa uma única interface Textual e alterna entre dois painéis:

- Painel/lista de ações.
- Painel/lista de carregadores.

Não deve haver no arquivo:

```text
push_screen
push_screen_wait
wait_for_dismiss
```

Validações feitas nas versões anteriores conferiram explicitamente a ausência desses termos.

### Estilo da primeira tela

Requisitos consolidados:

- Título da aplicação: `cansu`.
- Não mostrar título visível grande tipo “CANsu - canivete suíço”.
- Não mostrar frase de ajuda tipo “Pressione a letra...”.
- Tela Textual normal, sem moldura/cartão centralizado.
- Ações alinhadas no canto superior esquerdo.
- Sem espaçamento extra entre as linhas.
- A primeira tela possui linha de seleção, como a segunda tela.
- A seleção pode ser feita por setas + Enter.
- Também pode ser feita por tecla direta.
- Cada ação tem uma letra colorida dentro da própria frase, sem colchetes.

### Estilo da segunda tela

Requisitos consolidados:

- Sem frase “Selecione carregador para...”.
- Sem orientação “Use as setas e Enter...”.
- Sem moldura de janela.
- Lista de carregadores em largura total.
- Lista alinhada no canto superior esquerdo.
- Seleção por setas + Enter.

## Datas

As ações que dependem de data usam **a data de hoje calculada no `cansu.py`**, não no shell remoto.

Formato usado:

```text
YYYY-MM-DD
```

Exemplo:

```text
2026-05-15
```

Isso foi escolhido para facilitar futuras ações como “ontem”, “data específica” ou “últimos N dias”.

## Ações implementadas

### 1. Pegar cargas do log do dia

Frase exibida:

```text
Pegar cargas do log do dia
```

Tecla:

```text
g
```

Letra colorida: o `g` em “Pegar”.

Comando remoto equivalente:

```bash
cd "$HOME/Projects/chargepoint" && \
python3.10 cargasdolog3.py "/media/pendrive/log/YYYY-MM-DD/" --verbose=less
```

Observações:

- A saída aparece diretamente no terminal local.
- Foi validado em carregadores como `poli` e `km3-1`.
- O `ssh -tt` ajuda caso `--verbose=less` use TTY.

Exemplo de saída real:

```text
2026-05-15T06:18:25.365 |   4,559 kWh | 00:11:18 | ccs
2026-05-15T08:08:49.499 |  24,318 kWh | 00:37:03 | ccs
2026-05-15T10:10:38.452 |  11,085 kWh | 00:21:38 | chademo
2026-05-15T11:15:57.286 |  19,243 kWh | 01:03:11 | chademo
```

### 2. Listar bits de fonte dos módulos de potência, hoje

Frase exibida:

```text
Listar bits de fonte dos módulos de potência, hoje
```

Tecla:

```text
m
```

Letra colorida: o `m` em “módulos”.

Comando remoto equivalente:

```bash
grep -a -E "module1|module2" "/media/pendrive/log/YYYY-MM-DD"/*.csv \
  | grep -a -v "clear" \
  | awk -F';' '!seen[$4]++'
```

Detalhes importantes:

- `module1|module2`: captura linhas dos dois módulos.
- `grep -v "clear"`: remove estados sem bits ativos.
- `awk -F';' '!seen[$4]++'`: imprime somente a primeira ocorrência de cada valor da 4ª coluna.
- O `*.csv` precisa ficar **fora das aspas**:

Correto:

```bash
"/media/pendrive/log/YYYY-MM-DD"/*.csv
```

Errado:

```bash
"/media/pendrive/log/YYYY-MM-DD/*.csv"
```

O erro já ocorreu e produziu:

```text
grep: /media/pendrive/log/2026-05-15/*.csv: No such file or directory
```

### 3. Listar erros e warnings do journal de hoje

Frase exibida:

```text
Listar erros e warnings do journal de hoje
```

Tecla:

```text
w
```

Letra colorida: o `w` em “warnings”.

Objetivo:

- Consultar `journalctl` remoto do dia atual.
- Filtrar mensagens relevantes de erro/warning/falhas/exceções.
- A ação trouxe várias informações inesperadas e úteis em testes práticos.

### 4. Listar erros e warnings do journal de hoje, ignorar system lag

Frase exibida:

```text
Listar erros e warnings do journal de hoje, ignorar system lag
```

Tecla:

```text
s
```

Letra colorida: o `s` em “system lag”.

Diferença para a ação anterior:

- Faz o mesmo filtro de erros/warnings.
- Remove linhas contendo `system lag`.

Filtro adicional equivalente:

```bash
grep -a -vi 'system lag'
```

### 5. Verificar pendrive e resumo dos logs

Frase exibida:

```text
Verificar pendrive e resumo dos logs
```

Tecla:

```text
p
```

Letra colorida: o `p` em “pendrive”.

Objetivo:

Mostrar informações consultivas sobre disco/pendrive/logs.

Deve mostrar:

- Uso de disco.
- Uso de `/media/pendrive`.
- Quantidade de pastas em `/media/pendrive/log`.
- Pasta de log mais antiga.
- Pasta de log mais recente.

Observação:

- O número de pastas é usado como aproximação do número de dias com logs, mesmo que nem todos estejam completos.

### 6. Mostrar erros de filesystem, pendrive, USB ou I/O no journal

Frase exibida:

```text
Mostrar erros de filesystem, pendrive, USB ou I/O no journal
```

Tecla:

```text
f
```

Letra colorida: o `f` em “filesystem”.

Objetivo:

- Consultar somente o `journalctl` do dia.
- Filtrar mensagens relacionadas a filesystem, pendrive, USB e I/O.
- É uma ação somente leitura.
- Não desmonta unidade.
- Não roda `fsck`.
- Não tenta reparar nada.
- Não escreve no sistema.

Após testes, apareceram centenas de linhas informativas do NetworkManager como:

```text
NetworkManager[967]: <info> device (...): state change: failed -> disconnected
NetworkManager[967]: <info> device (...): state change: disconnected -> prepare
```

Essas linhas são potencialmente relevantes para rede, mas poluem a ação de filesystem/USB/I/O. Foi decidido filtrar fora mensagens informativas/debug, sem remover termos amplos como `fail`, `failed` e `error`.

Filtro adicional adotado:

```bash
grep -aEv '<info>|<debug>'
```

Racional:

- Não filtrar `NetworkManager` inteiro, pois ele poderia emitir `<warn>` ou `<error>` útil.
- Filtrar `<info>` e `<debug>` é mais elegante e preserva warnings/errors.

## Comandos/funções sugeridos mas ainda não implementados

Sugestões consideradas úteis para futuras versões:

```text
Listar falhas de reboot/shutdown do sistema
Mostrar histórico recente de queda/subida do chargepoint.service
Listar ocorrências de WebSocket disconnect/reconnect hoje
Listar falhas de comunicação serial hoje
Listar ocorrências de emergency diferente de zero hoje
Listar sessões de carga incompletas ou interrompidas hoje
Mostrar resumo de estados de carga encontrados hoje
Listar temperaturas máximas registradas hoje
Listar linhas com leakage current fora de zero hoje
Listar linhas com normalized resistance suspeita hoje
Verificar últimos boots e tempo ligado do sistema
Listar arquivos de log criados hoje e seus tamanhos
Mostrar maior arquivo de log no pendrive
Verificar se há logs sendo gravados nos últimos minutos
Listar ocorrências de traceback Python hoje
Listar exceções asyncio/websocket/serial hoje
Mostrar uso de memória e processos Python ativos
Listar falhas de DNS, rede, VPN ou modem hoje
Mostrar versão/hash/data dos arquivos principais do projeto remoto
```

Sugestões priorizadas anteriormente:

```text
Listar ocorrências de WebSocket disconnect/reconnect hoje
Mostrar erros de filesystem, pendrive, USB ou I/O no journal
Verificar se há logs sendo gravados nos últimos minutos
Listar ocorrências de traceback Python hoje
Mostrar resumo de estados de carga encontrados hoje
```

## Decisões de implementação importantes

### Execução remota

A execução remota deve usar `subprocess.run(...)` sem capturar `stdout`/`stderr`, para que a saída do comando remoto apareça naturalmente no terminal local.

Evitar:

```python
capture_output=True
```

Preferir herdar `stdin`, `stdout` e `stderr` do terminal.

### Montagem de comandos

O comando local SSH deve ser montado como lista de argumentos Python, não string única local.

A string única fica apenas para o comando remoto, que será interpretado pelo shell remoto.

### Escapes de shell

Há trechos delicados com `awk`, aspas simples e aspas duplas. O teste manual que funcionou para a ação de módulos foi:

```bash
ssh -tt -o BatchMode=yes -o PreferredAuthentications=publickey -o IdentityAgent=none \
  -p 5022 -i ~/.ssh/id_ed25519_cp -o IdentitiesOnly=yes admin@10.53.1.21 \
'grep -a -E "module1|module2" "/media/pendrive/log/$(date +%F)"/*.csv | grep -a -v "clear" | awk -F";" '\''!seen[$4]++'\'''
```

No `cansu.py`, preferir montar o comando remoto de forma explícita já com a data calculada em Python.

## Validações esperadas antes de devolver nova versão

Sempre que modificar `cansu.py`, validar pelo menos:

```bash
python3 -m py_compile /mnt/data/cansu.py
```

Também conferir ausência de navegação problemática:

```bash
grep -nE 'push_screen|push_screen_wait|wait_for_dismiss' /mnt/data/cansu.py
```

Resultado desejado:

```text
nenhuma ocorrência
```

Quando relevante, conferir presença de opções SSH:

```text
IdentityAgent=none
IdentitiesOnly=yes
id_ed25519_cp
```

## Histórico resumido de versões relevantes

- `v5`: primeira versão validada ponta a ponta com SSH usando chave correta e `IdentityAgent=none`.
- `v7`: corrigiu glob `*.csv` da ação de módulos, deixando `*.csv` fora das aspas.
- `v10`: ajustou layout enxuto da segunda tela.
- `v11`: adicionou ações de erros/warnings do journal e pendrive/resumo dos logs.
- `v12`: adicionou variação de erros/warnings ignorando `system lag`.
- `v13`: primeira tela passou a ter linha de seleção, mantendo hotkeys coloridas.
- `v14`: adicionou ação de filesystem/pendrive/USB/I/O no journal.
- `v15`: filtrou `<info>` e `<debug>` na ação de filesystem/pendrive/USB/I/O.

## Preferências de estilo do usuário para este utilitário

- Visual limpo, estilo terminal/Textual básico.
- Evitar títulos e textos explicativos redundantes.
- Preferência por ações autoexplicativas.
- Letra de ativação colorida dentro da frase, sem colchetes.
- Gosta de refinamentos visuais simples, mas sem prejudicar robustez.
- Prefere que a ferramenta seja prática, incremental e de engenharia, não “polida demais” como produto comercial.

