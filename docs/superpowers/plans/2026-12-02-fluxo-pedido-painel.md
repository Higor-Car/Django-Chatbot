# Fluxo de pedido + painel de pedidos — Plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** O cliente monta e confirma um pedido pelo chat, e o dono vê e atende os pedidos num painel em `/pedidos/`.

**Architecture:** O Llama devolve a cada mensagem um JSON com a resposta e o estado do pedido; o código valida o estado, grava um `Pedido` em rascunho e calcula o total. O cliente confirma por botão (view própria, sem Ollama). O painel é uma página protegida por login que consulta o servidor a cada ~5 s e toca um som quando chega pedido novo.

**Tech Stack:** Django 6.1.3 (projeto `config`, app `chatbot`), SQLite, Ollama local (llama3.2) com saída estruturada, JavaScript puro (sem bibliotecas).

**Spec:** `docs/superpowers/specs/2026-12-01-fluxo-pedido-painel-design.md`

## Global Constraints

- Interface e mensagens em português do Brasil; fuso `America/Sao_Paulo`.
- O total do pedido é SEMPRE calculado pelo código; o modelo nunca decide preço, total nem confirmação.
- Quantidade por item: inteiro de 1 a 20. Dinheiro mostrado como `R$ 25,00` (vírgula, 2 casas).
- Nenhuma dependência nova além do Django; sem WebSocket, sem bibliotecas JS; som por WebAudio (sem arquivo de áudio).
- Nada de automação não oficial do WhatsApp; nenhum aviso externo (Telegram etc.) neste plano.
- Testes: `python manage.py test chatbot` (Windows: `.venv\Scripts\python.exe manage.py test chatbot`); Ollama sempre mockado.
- Ambiente do executor (VM Linux): o índice de pacotes só oferece Django ≤ 5.2.x. Use um venv FORA da pasta do projeto (`python3 -m venv /tmp/v && /tmp/v/bin/pip install "Django>=5.2,<5.3"`) e rode com `PYTHONDONTWRITEBYTECODE=1 /tmp/v/bin/python manage.py test chatbot`. A suíte final também deve ser rodada pelo Higor no Windows (Django 6.1.3).
- Linha de base: `test_envia_prompt_de_sistema_e_historico` JÁ falha hoje (o prompt de sistema agora inclui o cardápio). Task 3 o conserta.
- Testes novos ficam em `chatbot/tests_pedido.py` e `chatbot/tests_painel.py` (o `unittest` do Django os descobre); testes existentes de `chatbot/tests.py` só mudam onde indicado.
- Commits em Conventional Commits em português (como o histórico: `feat(chatbot): ...`). O Higor autoriza os commits; sem autorização, o executor apenas sugere a mensagem de cada tarefa.
- O Higor quer entender o código: a cada tarefa, explicar o que cada parte nova faz e, nas partes novas para ele (estado do pedido, saída estruturada, polling), destacar isso na hora.
- Fora do escopo (já anotado na spec): a barra lateral do chat lista todas as conversas para qualquer visitante.

## Revisão de 06/12/2026 (depois do teste real com o Llama 3.2) — vale mais que as Tasks 3 e 4 abaixo

O Llama 3.2 (3B), pedido para conversar E preencher o JSON na mesma chamada, deixou `itens` vazio, inventou itens e dados (tipo, pagamento) e repetiu o cardápio na fala. Por isso o desenho mudou:

- **Duas chamadas, cada uma com um trabalho** (`chatbot/ollama.py`): `extrair_pedido(mensagens, rascunho_texto)` devolve só os dados do pedido (JSON, `ESQUEMA_EXTRACAO`, temperatura 0, uma nova tentativa se o JSON vier inválido); `gerar_fala(mensagens, rascunho_texto, proximo_passo)` escreve a resposta em texto livre. `gerar_turno` deixou de existir.
- **O modelo copia o NOME do produto** (`{'produto': 'Espeto de carne', 'quantidade': 2}`), e o código acha o produto (`pedido._resolver_produto`); `produto_id` continua aceito. O cardápio no prompt NÃO tem mais ids (`montar_cardapio(com_ids=False)`).
- **Quem conduz a conversa é o código:** `pedido.instrucao_conversa(pedido)` diz qual é o PRÓXIMO PASSO (ex.: "pergunte apenas o telefone"), calculado a partir de `faltando`.
- **Travas contra invenção** em `aplicar_estado(pedido, estado, falas_cliente)`: campo ou item só entra se as falas do cliente o sustentam.
- **Prompts:** `CHATBOT_SYSTEM_PROMPT` (só conversa) e `CHATBOT_EXTRACAO_PROMPT` (só extração), em `config/settings.py`.
- **Task 4, fluxo da view `enviar_mensagem`:** `rascunho = obter_rascunho(conversa)`; `dados = extrair_pedido(historico, descrever_rascunho(rascunho))`; `aplicar_estado(rascunho, dados, falas_cliente)`; `resposta = gerar_fala(historico, proximo_passo=instrucao_conversa(rascunho))` (o bloco `PEDIDO ATUAL` vai SÓ para a extração; na fala o modelo o copiava, com ids internos); só então salvar as mensagens (tudo no `transaction.atomic()` que já existe; se qualquer chamada levantar `OllamaError`, nada é salvo). Depois disso `gerar_resposta` (transitória) é removida. Mocks dos testes: `chatbot.views.extrair_pedido` e `chatbot.views.gerar_fala`.
- **Ainda em aberto:** a extração devolve a lista COMPLETA de itens e substitui a anterior; se o modelo "esquecer" um item antigo, ele some. Se aparecer em teste real, trocar para "só acrescenta/atualiza o que foi citado, e remove só o que o cliente cancelou".

## Review Focus

1. Modelo devolve JSON quebrado, `produto_id` inexistente/indisponível, ou quantidade 0, negativa, texto ou > 20 → o item é descartado e o pedido não se corrompe (Tasks 2 e 3).
2. Cliente clica em "Confirmar" duas vezes (ou em pedido incompleto) → só um pedido `novo` e erro claro no segundo clique (Tasks 2 e 4).
3. Nome/endereço/observação com HTML (`<script>`) chegam escapados no painel do dono (Task 6).
4. Visitante sem login (ou logado sem `is_staff`) não vê pedidos nem muda status (Task 6).
5. Telefone digitado com máscara ("(64) 99236-6181") vira só dígitos; entrega sem endereço não pode ser confirmada, retirada pode (Task 2).
6. Modelo acrescenta item que o cliente não pediu (visto em teste real em 06/12/2026: pedido de 2 espetos de carne veio com Coca e Pepsi) → `aplicar_estado(..., falas_cliente)` descarta o item cujo nome o cliente não citou (Task 2/4).

---

### Task 1: Models `Pedido` e `ItemPedido`, migração e admin

**Files:**
- Modify: `chatbot/models.py`, `chatbot/admin.py`
- Create: `chatbot/migrations/0003_pedido_itempedido.py` (gerada por `makemigrations`), `chatbot/tests_pedido.py`

**Interfaces:**
- Produces:
  - `Pedido(conversa FK→Conversa related_name='pedidos' CASCADE, status, nome_cliente CharField(100, blank), telefone CharField(20, blank), tipo CharField(10, blank), endereco CharField(200, blank), pagamento CharField(10, blank), observacao CharField(200, blank), criado_em auto_now_add, confirmado_em DateTimeField(null, blank), atualizado_em auto_now)`
  - `Pedido.Status` (TextChoices): `RASCUNHO='rascunho'`, `NOVO='novo'`, `EM_PREPARO='em_preparo'`, `A_CAMINHO='a_caminho'`, `PRONTO='pronto'`, `ENTREGUE='entregue'`, `CANCELADO='cancelado'`; `Pedido.Tipo`: `ENTREGA='entrega'`, `RETIRADA='retirada'`; `Pedido.Pagamento`: `DINHEIRO='dinheiro'`, `PIX='pix'`, `CARTAO='cartao'`
  - `Pedido.total -> Decimal` (propriedade, soma dos subtotais)
  - `ItemPedido(pedido FK related_name='itens' CASCADE, produto FK→Produto null/blank SET_NULL, nome CharField(100), preco_unitario Decimal(8,2), quantidade PositiveSmallIntegerField)`, `ItemPedido.subtotal -> Decimal`
  - Restrição `UniqueConstraint(fields=['conversa'], condition=Q(status='rascunho'), name='um_rascunho_por_conversa')`

- [ ] **Step 1: Escrever os testes que falham** em `chatbot/tests_pedido.py`, classe `PedidoModelTests`:
  - `test_total_soma_subtotais`: itens 2×`Decimal('10.00')` e 1×`Decimal('5.50')` → `pedido.total == Decimal('25.50')`; pedido sem itens → `Decimal('0')`.
  - `test_so_um_rascunho_por_conversa`: criar segundo `rascunho` na mesma conversa dentro de `transaction.atomic()` levanta `IntegrityError`; um pedido `novo` na mesma conversa é permitido.
  - `test_item_guarda_copia_do_produto`: apagar o `Produto` deixa `item.produto is None` com `nome` e `preco_unitario` intactos.
  - `test_admin_lista_pedidos`: superusuário logado abre `reverse('admin:chatbot_pedido_changelist')` → 200.
- [ ] **Step 2: Rodar** `python manage.py test chatbot.tests_pedido` → Expected: FAIL (`ImportError`/`Pedido`).
- [ ] **Step 3: Implementar** os models acima em `chatbot/models.py` (`ordering = ['-criado_em']` no `Pedido`; `__str__` = `Pedido #<id>`), rodar `makemigrations chatbot`, e registrar em `admin.py`: `ItemPedidoInline` (TabularInline, `extra=0`) dentro de `PedidoAdmin` com `list_display=('id','status','tipo','nome_cliente','confirmado_em')` e `list_filter=('status','tipo')`.
- [ ] **Step 4: Rodar a suíte inteira** → Expected: só o teste de base (`test_envia_prompt_de_sistema_e_historico`) falha; os novos passam.
- [ ] **Step 5: Commit** `feat(chatbot): adiciona models Pedido e ItemPedido com admin` (arquivos: models, admin, migração, tests_pedido).

---

### Task 2: Regras do pedido (`chatbot/pedido.py`)

**Files:**
- Create: `chatbot/pedido.py`
- Modify: `chatbot/tests_pedido.py`

**Interfaces:**
- Consumes: `Pedido`, `ItemPedido`, `Produto`, `Conversa` (Task 1).
- Produces (todas em `chatbot/pedido.py`):
  - `LIMITE_QUANTIDADE = 20`
  - `class PedidoIncompleto(Exception)` com atributo `faltando: list[str]`
  - `formatar_reais(valor: Decimal) -> str` → `'R$ 25,00'`
  - `obter_rascunho(conversa: Conversa) -> Pedido` (devolve o rascunho da conversa ou cria um)
  - `aplicar_estado(pedido: Pedido, estado: dict) -> None`
  - `faltando(pedido: Pedido) -> list[str]`
  - `resumo(pedido: Pedido) -> dict`
  - `descrever_rascunho(pedido: Pedido) -> str`
  - `confirmar(pedido: Pedido) -> None`

Formato de `estado` (vem do modelo, Task 3): `{'itens': [{'produto_id', 'quantidade'}], 'nome_cliente', 'telefone', 'tipo', 'endereco', 'pagamento', 'observacao'}` — chaves podem faltar.

Formato de `resumo`: `{'id': int, 'itens': [{'nome', 'quantidade', 'preco_unitario', 'subtotal'}], 'total': 'R$ 25,00', 'completo': bool, 'faltando': [str], 'nome_cliente', 'telefone', 'tipo', 'endereco', 'pagamento', 'observacao'}` (valores em reais já formatados).

- [ ] **Step 1: Escrever os testes que falham** (classe `RegrasPedidoTests`, com helper `criar_produto(nome, preco, disponivel=True)`):
  - `test_aplicar_estado_grava_itens_com_copia_de_nome_e_preco`: produto R$ 12,50 ×2 → item com `nome`, `preco_unitario == Decimal('12.50')`, `resumo['total'] == 'R$ 25,00'`.
  - `test_descarta_itens_invalidos`: ids inexistentes, produto indisponível, quantidade `0`, `-1`, `21`, `'dois'`, `None`, `produto_id` `None` → `resumo['itens'] == []`.
  - `test_aceita_numeros_como_texto`: `{'produto_id': str(p.pk), 'quantidade': '2'}` é aceito.
  - `test_itens_repetidos_somam_com_teto_de_20`: mesmo produto 15 e 10 → quantidade 20.
  - `test_itens_do_modelo_substituem_os_anteriores`: segunda chamada com outra lista troca os itens; lista vazia esvazia.
  - `test_telefone_guarda_so_digitos_e_exige_dez`: `'(64) 99236-6181'` → `'64992366181'`; `'12345'` mantém o valor mas `faltando` contém `'telefone'`.
  - `test_campo_vazio_ou_invalido_nao_apaga_valor_anterior`: nome `'Ana'` depois `''` continua `'Ana'`; tipo `'entrega'` depois `'voando'` continua `'entrega'`.
  - `test_faltando_entrega_exige_endereco_e_retirada_nao`: rascunho completo com `tipo='entrega'` sem endereço → `'endereço'` em `faltando`; trocando para `'retirada'` → `resumo['completo'] is True`.
  - `test_confirmar_vira_novo_e_grava_hora`; segunda chamada em instância ainda `rascunho` (obtida antes) levanta `PedidoIncompleto`.
  - `test_confirmar_incompleto_lista_o_que_falta`: `PedidoIncompleto.faltando` é a lista de `faltando()`.
  - `test_confirmar_rejeita_item_de_produto_indisponivel` (produto marcado `disponivel=False` ou apagado depois de entrar no rascunho) → `PedidoIncompleto`, pedido continua `rascunho`.
  - `test_confirmar_mantem_o_preco_que_o_cliente_viu`: preço do produto muda depois de o cliente ver o resumo e antes de confirmar → o pedido confirmado mantém o `preco_unitario` e o total que o cliente viu (decisão do Higor em 06/12/2026: o cliente paga o preço que viu).
  - `test_obter_rascunho_reusa_e_cria_novo_apos_confirmar`.
  - `test_descrever_rascunho`: vazio → `'PEDIDO ATUAL: vazio.'`; com itens → texto começa com `'PEDIDO ATUAL:'` e contém nome, quantidade e `produto_id` de cada item e os dados do cliente já informados.
- [ ] **Step 2: Rodar** `python manage.py test chatbot.tests_pedido` → Expected: FAIL (`ModuleNotFoundError: chatbot.pedido`).
- [ ] **Step 3: Implementar `chatbot/pedido.py`.** Regras: `aplicar_estado` roda dentro de `transaction.atomic()`; a lista de itens do estado SUBSTITUI os itens do rascunho (após validar: produto existente e `disponivel`, quantidade inteira 1..20, aceitando `int` ou texto de dígitos, `bool` não vale); campos de texto são aparados e cortados no `max_length`; `tipo` e `pagamento` só valem se estiverem nas choices; campos vazios/inválidos NÃO apagam o valor guardado; `telefone` guarda só dígitos (ao máximo 20). `faltando` devolve, nesta ordem, os que se aplicam: `'itens do pedido'`, `'seu nome'`, `'telefone'` (< 10 dígitos), `'entrega ou retirada'`, `'endereço'` (só se entrega), `'forma de pagamento'`. `confirmar` faz, em `transaction.atomic()`: reconferir `faltando` e itens (produto não nulo e disponível, senão `PedidoIncompleto(['item indisponível: <nome>'])`), SEM reprecificar (os itens mantêm o `preco_unitario` que o cliente viu no resumo) e trocar o status com `Pedido.objects.filter(pk=..., status='rascunho').update(status='novo', confirmado_em=timezone.now())`; se nenhuma linha for afetada, `PedidoIncompleto(['pedido já confirmado'])`; no fim, atualizar a instância com `refresh_from_db()`.
- [ ] **Step 4: Rodar** `python manage.py test chatbot.tests_pedido` → Expected: PASS.
- [ ] **Step 5: Commit** `feat(chatbot): regras do pedido (rascunho, validação, resumo e confirmação)`.

---

### Task 3: Saída estruturada do Ollama e cardápio com ids

**Files:**
- Modify: `chatbot/ollama.py`, `chatbot/cardapio.py`, `config/settings.py` (`CHATBOT_SYSTEM_PROMPT`), `chatbot/tests.py` (classe `ClienteOllamaTests`), `chatbot/tests_pedido.py`

**Interfaces:**
- Consumes: `montar_cardapio()` (existente).
- Produces:
  - `ESQUEMA_TURNO: dict` em `chatbot/ollama.py` (JSON Schema, ver abaixo)
  - `gerar_turno(mensagens: list[dict], rascunho_texto: str = '') -> dict` substitui `gerar_resposta`; devolve SEMPRE um dict com as chaves `resposta` (str não vazia), `itens` (list), `nome_cliente`, `telefone`, `tipo`, `endereco`, `pagamento`, `observacao` (str, `''` quando ausentes).
  - Linhas do cardápio passam a `- [<id>] <nome> (<descrição>): R$ 12,50`.

`ESQUEMA_TURNO` (valores fixados): objeto com `properties` `resposta` (string), `itens` (array de objetos `{produto_id: integer, quantidade: integer}`, ambos obrigatórios), `nome_cliente`, `telefone`, `endereco`, `observacao` (string), `tipo` (string, enum `['', 'entrega', 'retirada']`), `pagamento` (string, enum `['', 'dinheiro', 'pix', 'cartao']`); todas as 8 chaves em `required`.

- [ ] **Step 1: Escrever/ajustar os testes** (em `ClienteOllamaTests`, mockando `urlopen` como hoje; `RespostaFalsa` devolve `{'message': {'content': <JSON em texto>}}`):
  - `test_envia_prompt_de_sistema_e_historico` (consertar a base): o `system` esperado é `'Seja breve.\n\nNenhum item está disponível no momento.'`, o payload tem `format == ESQUEMA_TURNO`, e o retorno é o dict completo com `resposta == 'Olá!'`, `itens == []` e strings vazias.
  - `test_rascunho_vai_no_system_prompt`: com `rascunho_texto='PEDIDO ATUAL: vazio.'` o system termina com esse texto.
  - `test_json_invalido_tenta_de_novo_uma_vez`: 1ª resposta `'isso não é json'`, 2ª válida → `urlopen` chamado 2 vezes, retorna o dict da 2ª.
  - `test_json_invalido_duas_vezes_vira_erro_amigavel`: levanta `OllamaError` com `'resposta inválida'`.
  - `test_resposta_vazia_no_json_e_invalida`: `{'resposta': '  '}` conta como inválida.
  - Os 2 testes de erro existentes (Ollama desligado, modelo não baixado) apenas trocam `gerar_resposta` por `gerar_turno`.
  - Em `tests_pedido.py`, `CardapioTests.test_cardapio_mostra_id_de_cada_produto`: `f'[{p.pk}] Jantinha'` aparece em `montar_cardapio()`.
- [ ] **Step 2: Rodar** `python manage.py test chatbot` → Expected: FAIL (`gerar_turno` não existe).
- [ ] **Step 3: Implementar `gerar_turno`** em `ollama.py`: extrair a chamada HTTP e o tratamento de erros atuais para uma função interna reaproveitada; o payload ganha `'format': ESQUEMA_TURNO`; o conteúdo é `json.loads`; inválido (JSON ruim, não-objeto ou `resposta` vazia) → uma nova tentativa, e na segunda falha `OllamaError('O modelo devolveu uma resposta inválida. Tente de novo.')`; chaves ausentes preenchidas com os padrões. System = prompt + cardápio + (`'\n\n' + rascunho_texto` se houver). Manter `gerar_resposta` como wrapper transitório (`return gerar_turno(mensagens)['resposta']`), porque a view ainda a importa; ela é removida na Task 4, quando a view passa a usar `gerar_turno`. Em `settings.py`, o `CHATBOT_SYSTEM_PROMPT` passa a: pedir, nessa ordem, itens → nome e telefone → entrega ou retirada (e endereço) → forma de pagamento → observação opcional; mandar usar como `produto_id` o número entre colchetes do cardápio; mandar repetir em `itens` o pedido COMPLETO a cada resposta (usando o bloco `PEDIDO ATUAL`) e manter os dados já informados; proibir dizer o total (o sistema o mostra); mandar avisar o cliente de que, quando tudo estiver preenchido, deve apertar o botão "Confirmar pedido" (o modelo nunca confirma).
- [ ] **Step 4: Rodar** `python manage.py test chatbot.tests_pedido chatbot.tests.ClienteOllamaTests` → Expected: PASS. (Os testes de `ChatViewsTests` ainda apontam para `gerar_resposta` e serão ajustados na Task 4.)
- [ ] **Step 5: Commit** `feat(chatbot): saída estruturada do Ollama (gerar_turno) e cardápio com ids`.

---

### Task 4: Chat passa a montar o rascunho; view de confirmação

**Files:**
- Modify: `chatbot/views.py`, `chatbot/urls.py`, `chatbot/tests.py` (classe `ChatViewsTests`), `chatbot/tests_pedido.py`

**Interfaces:**
- Consumes: `gerar_turno`, `OllamaError` (Task 3); `obter_rascunho`, `aplicar_estado`, `resumo`, `descrever_rascunho`, `confirmar`, `PedidoIncompleto`, `formatar_reais` (Task 2).
- Produces:
  - `enviar_mensagem` responde `{'resposta': str, 'titulo': str, 'pedido': <resumo do rascunho>}`.
  - `confirmar_pedido(request, conversa_id)` — URL `chatbot:confirmar_pedido` = `conversas/<int:conversa_id>/pedido/confirmar/` (só POST). Sucesso: `200 {'resposta': 'Pedido #<id> confirmado! Total: R$ x. Já avisamos o Ponto Frio.', 'numero': <id>, 'total': 'R$ x'}` e essa `resposta` é salva como `Mensagem` do assistente (sobrevive ao recarregar). Falha de regra: `400 {'erro': 'Seu pedido ainda não está completo: <itens de faltando separados por vírgula>.'}` — em caso de `'pedido já confirmado'` o texto é o mesmo formato. Esta view NÃO chama o Ollama.

- [ ] **Step 1: Ajustar testes existentes de `ChatViewsTests`** para a nova API: o alvo do mock passa a `chatbot.views.gerar_turno` com helper `turno(resposta='ok', **campos)` que devolve o dict completo do Task 3; `test_enviar_salva_mensagens_e_define_titulo` espera `gerar.assert_called_once_with([{'role': 'user', 'content': 'Como você está?'}], 'PEDIDO ATUAL: vazio.')` e confere `resposta` e `titulo` do JSON (a chave `pedido` agora existe); os testes de histórico/limite/erro/validação continuam iguais na intenção.
- [ ] **Step 2: Escrever os testes novos** (`ChatPedidoTests` em `tests_pedido.py`):
  - `test_enviar_aplica_estado_do_modelo_ao_rascunho`: turno com 2×produto de R$ 12,50 → `Pedido` em rascunho tem o item; `json['pedido']['total'] == 'R$ 25,00'`, `['completo'] is False`.
  - `test_total_vem_do_codigo_nao_do_modelo`: o dict do turno traz `'total': 'R$ 1,00'` extra → ignorado.
  - `test_erro_do_ollama_nao_altera_o_rascunho` (status 503, itens do rascunho inalterados).
  - `test_enviar_manda_o_rascunho_atual_ao_modelo`: 2ª mensagem recebe `descrever_rascunho` com o item da 1ª.
  - `test_confirmar_pedido_completo`: 200, `json['numero'] == pedido.pk`, status `novo`, existe `Mensagem` do assistente contendo `#<pk>`.
  - `test_confirmar_incompleto_responde_400`: `erro` começa com `'Seu pedido ainda não está completo'`, status continua `rascunho`.
  - `test_confirmar_duas_vezes_gera_um_so_pedido_novo`: 2º POST → 400 e `Pedido.objects.filter(status='novo').count() == 1`.
  - `test_confirmar_exige_post`: GET → 405.
- [ ] **Step 3: Rodar** `python manage.py test chatbot` → Expected: FAIL.
- [ ] **Step 4: Implementar** em `views.py`: `enviar_mensagem` chama `obter_rascunho(conversa)` antes do Ollama, passa `descrever_rascunho(rascunho)` como 2º argumento de `gerar_turno`, e DENTRO do `transaction.atomic()` que já salva as mensagens chama `aplicar_estado(rascunho, turno, falas_cliente)`, onde `falas_cliente` é todas as mensagens do CLIENTE da conversa (`papel='user'`, mais a mensagem atual) juntas com `\\n` (trava contra dado inventado, descoberta em teste real com o Llama em 06/12/2026); a resposta inclui `'pedido': resumo(rascunho)`. Criar `confirmar_pedido` (`@require_POST`) e a rota.
- [ ] **Step 5: Rodar a suíte inteira** → Expected: PASS (nenhuma falha restante).
- [ ] **Step 6: Commit** `feat(chatbot): chat monta o rascunho do pedido e permite confirmar`.

---

### Task 5: Cartão de resumo e botão "Confirmar pedido" no chat

**Files:**
- Modify: `chatbot/views.py` (view `chat`), `chatbot/templates/chatbot/chat.html`, `chatbot/tests_pedido.py`

**Interfaces:**
- Consumes: `resumo`, `obter_rascunho` (Task 2); resposta `pedido` de `enviar_mensagem` e `chatbot:confirmar_pedido` (Task 4).
- Produces: contexto `resumo_pedido` na view `chat` (resumo do rascunho quando há conversa, senão `None`); no HTML, `{{ resumo_pedido|json_script:"dados-pedido" }}` e um cartão `#resumo-pedido` (oculto até haver itens) acima do formulário de envio.

- [ ] **Step 1: Escrever os testes que falham** (`ChatPaginaPedidoTests`):
  - `test_pagina_embute_resumo_do_rascunho`: rascunho com 1 item → resposta de `chatbot:conversa` contém `id="dados-pedido"` e o nome do item.
  - `test_nomes_com_html_vao_escapados_na_pagina`: produto `'<b>X</b>'` no rascunho → a página NÃO contém `<b>X</b>` cru.
  - `test_pagina_aponta_para_a_url_de_confirmacao`: contém `reverse('chatbot:confirmar_pedido', args=[pk])`.
- [ ] **Step 2: Rodar** → Expected: FAIL.
- [ ] **Step 3: Implementar.** View `chat`: `resumo_pedido = resumo(obter_rascunho(conversa)) if conversa else None`. Template: cartão com lista de itens, total, linha "Falta: …" e botão "Confirmar pedido" (desabilitado enquanto `completo` for falso). JS dentro do `<script>` existente: `mostrarResumo(pedido)` desenha o cartão usando `textContent`/`createElement` (nunca `innerHTML` com dados do pedido); é chamada ao carregar (lendo `dados-pedido`) e depois de cada resposta de `enviar_mensagem` (`json.pedido`); o clique usa o helper `postar(url)` já existente, e em caso de sucesso esconde o cartão e adiciona `json.resposta` como balão do assistente (via `adicionar`), em caso de erro mostra `erro.message` como balão de erro. Seguir o visual existente (classes/variáveis CSS da página).
- [ ] **Step 4: Rodar a suíte** → Expected: PASS.
- [ ] **Step 5: Verificação manual (Higor, Windows, Ollama ligado):** `runserver`, cadastrar 2 produtos no admin, abrir uma conversa e pedir; conferir que o cartão aparece/atualiza, que o botão só habilita com tudo preenchido, que "Confirmar" mostra "Pedido #N confirmado!" e que recarregar a página mantém a mensagem e some com o cartão. Anotar qualquer pedido em que o modelo erre (para ajustar o prompt).
- [ ] **Step 6: Commit** `feat(chatbot): cartão de resumo e botão de confirmar pedido no chat`.

---

### Task 6: Painel do dono — login, lista e mudança de status

**Files:**
- Create: `chatbot/views_painel.py`, `chatbot/templates/chatbot/painel.html`, `chatbot/templates/chatbot/_painel_lista.html`, `chatbot/templates/chatbot/entrar.html`, `chatbot/tests_painel.py`
- Modify: `chatbot/pedido.py` (transições), `chatbot/urls.py`, `config/settings.py` (`LOGIN_URL = 'chatbot:entrar'`, `LOGIN_REDIRECT_URL = 'chatbot:painel'`, `LOGOUT_REDIRECT_URL = 'chatbot:entrar'`), `chatbot/tests_pedido.py` (transições)

**Interfaces:**
- Consumes: `Pedido` (Task 1); `formatar_reais` (Task 2).
- Produces:
  - Em `pedido.py`: `class TransicaoInvalida(ValueError)`; `proximo_passo(pedido: Pedido) -> str | None` (`novo→em_preparo`; `em_preparo→a_caminho` se `tipo=='entrega'`, senão `pronto`; `a_caminho→entregue`; `pronto→entregue`; demais `None`); `ROTULOS_PASSO: dict[str, str]` = `{'em_preparo': 'Iniciar preparo', 'a_caminho': 'Saiu para entrega', 'pronto': 'Pronto para retirada', 'entregue': 'Marcar como entregue'}`; `mudar_status(pedido: Pedido, novo_status: str) -> None` aceita só `proximo_passo(pedido)` ou `'cancelado'` (este só enquanto o pedido for `novo`, `em_preparo`, `a_caminho` ou `pronto`), senão `TransicaoInvalida`.
  - URLs (nomes em `chatbot:`): `entrar` = `entrar/` (`LoginView` com `entrar.html`), `sair` = `sair/` (`LogoutView`, POST), `painel` = `pedidos/`, `painel_lista` = `pedidos/lista/`, `painel_status` = `pedidos/<int:pedido_id>/status/` (POST com `novo_status`).
  - `painel_lista` devolve só o HTML de `_painel_lista.html`, cujo elemento raiz tem `data-novos="<ids dos pedidos com status novo, separados por vírgula, em ordem crescente>"`.
  - As 3 views do painel exigem `is_staff` (`staff_member_required(login_url='chatbot:entrar')`); o chat público não muda.

- [ ] **Step 1: Escrever os testes que falham.** Em `tests_pedido.py` (`TransicoesTests`): `proximo_passo` para cada status e para os dois tipos; `mudar_status` aceita o próximo passo e `'cancelado'`; levanta `TransicaoInvalida` para `novo→entregue`, `entregue→novo`, `cancelado→qualquer`, `rascunho→novo`. Em `tests_painel.py`:
  - `test_painel_exige_login`: anônimo e logado sem `is_staff` em `/pedidos/`, `/pedidos/lista/` → 302 para `/entrar/?next=...`.
  - `test_login_de_staff_leva_ao_painel`: POST em `chatbot:entrar` → redireciona para `chatbot:painel`.
  - `test_lista_mostra_so_confirmados`: rascunho nunca aparece; ativos antes dos finalizados; ativos do mais antigo (`confirmado_em`) para o mais novo.
  - `test_finalizados_so_de_hoje`: `entregue` com `atualizado_em` de ontem (via `queryset.update`) não aparece.
  - `test_lista_escapa_texto_do_cliente`: `nome_cliente`, `endereco` e `observacao` com `<script>alert(1)</script>` aparecem como `&lt;script&gt;…` e nunca crus.
  - `test_lista_expoe_ids_dos_novos`: dois `novo` (ids a, b) e um `em_preparo` → `data-novos="a,b"`.
  - `test_status_avanca_e_rejeita_invalido`: `novo→em_preparo` 200; `novo→entregue` 400 com `erro`; entrega `em_preparo→a_caminho` e retirada `em_preparo→pronto`; cancelar `novo` 200.
  - `test_status_exige_staff_e_post`: anônimo POST → 302 e status inalterado; GET staff → 405.
  - `test_painel_mostra_total_e_itens_do_pedido`.
- [ ] **Step 2: Rodar** `python manage.py test chatbot.tests_pedido chatbot.tests_painel` → Expected: FAIL.
- [ ] **Step 3: Implementar** as transições em `pedido.py`, as views em `views_painel.py` (a lista monta uma lista de cartões `{'pedido', 'proximo', 'rotulo'}`; ativos = `novo`, `em_preparo`, `a_caminho`, `pronto`; finalizados = `entregue`/`cancelado` com `atualizado_em` no dia de `timezone.localdate()`, mais recentes primeiro; `painel_status` captura `TransicaoInvalida` → `400 {'erro': ...}` e responde `{'ok': True, 'status': <novo>}`), as rotas e os templates. `painel.html` é uma página própria, simples e legível no celular (título, botão "Ativar som" fora da área da lista, `<div id="lista">` com `{% include '_painel_lista.html' %}`, `{% csrf_token %}`, formulário "Sair" por POST); cada cartão mostra número, hora, itens, total, tipo, endereço, pagamento, telefone, observação e os botões do próximo passo e "Cancelar".
- [ ] **Step 4: Rodar a suíte inteira** → Expected: PASS.
- [ ] **Step 5: Commit** `feat(chatbot): painel de pedidos com login e mudança de status`.

---

### Task 7: Atualização automática, som e documentação

**Files:**
- Create: `chatbot/static/chatbot/painel.js`
- Modify: `chatbot/templates/chatbot/painel.html`, `chatbot/tests_painel.py`, `README.md`

**Interfaces:**
- Consumes: `chatbot:painel_lista`, `chatbot:painel_status` e o atributo `data-novos` (Task 6).
- Produces: `painel.js` incluído por `painel.html` com `{% static %}`; a página expõe as URLs ao script por atributos `data-` (`data-url-lista` no `#lista`).

- [ ] **Step 1: Escrever os testes que falham:** `test_painel_carrega_o_script`: `/pedidos/` (staff) contém `chatbot/painel.js` e `id="ativar-som"`, e `finders.find('chatbot/painel.js')` não é `None`; `test_painel_expoe_url_da_lista`: contém `data-url-lista="/pedidos/lista/"`.
- [ ] **Step 2: Rodar** `python manage.py test chatbot.tests_painel` → Expected: FAIL.
- [ ] **Step 3: Implementar `painel.js`:** a cada 5 s (`setInterval`) busca `data-url-lista` e troca o `innerHTML` de `#lista` (o HTML vem do servidor, já escapado); guarda o conjunto anterior de `data-novos`, e se surgir um id que não estava nele: toca o som (só se o som estiver ativado) e destaca o cartão com uma classe CSS temporária; o botão `#ativar-som` cria/retoma um `AudioContext` no clique (os navegadores exigem gesto do usuário) e alterna o texto "Som ativado"; o som é um beep curto duplo (oscilador de ~880 Hz, ~0,3 s cada) gerado por WebAudio; cliques nos botões de status (delegação de eventos no `#lista`) fazem POST com `novo_status` e o token CSRF do `{% csrf_token %}` da página e depois atualizam a lista na hora; se a busca falhar, a resposta for redirecionada (sessão expirada) ou não for `ok`, mostrar um aviso fixo "Sem conexão ou sessão expirada — recarregue a página" e não trocar a lista; pausar a busca com a aba oculta (`document.hidden`) e buscar de novo ao voltar.
- [ ] **Step 4: README:** seção "Pedidos e painel" com: criar o usuário do dono (`manage.py createsuperuser`), abrir `http://localhost:8000/pedidos/`, ativar o som, e o fluxo cliente → confirmar → painel; atualizar a lista de testes/arquivos se existir.
- [ ] **Step 5: Rodar a suíte inteira** → Expected: PASS. Pedir ao Higor para rodar também no Windows (`.venv\Scripts\python.exe manage.py test chatbot`).
- [ ] **Step 6: Verificação manual ponta a ponta (Higor, Windows, Ollama ligado):** abrir `/pedidos/` num navegador (ou celular na mesma rede) e `/` em outro; fazer um pedido completo, confirmar e conferir que o cartão aparece em até ~5 s com som; avançar status até "entregue"; cancelar outro pedido; testar sem login (deve ir para `/entrar/`).
- [ ] **Step 7: Commit** `feat(chatbot): atualização automática e som no painel de pedidos` e, separado, `docs: documenta pedidos e painel no README`.
