# Fluxo de pedido + painel de pedidos (Ponto Frio)

Data: 2026-12-01 · Status: aguardando aprovação do Higor

## Intenção e porquê

Hoje o chatbot só conversa: conhece o cardápio (model `Produto`), mas o pedido
não existe como dado. Queremos que o cliente faça o pedido pelo chat e que o
dono do comércio (pai do Higor, Ponto Frio Distribuidora) veja o pedido pronto
num painel, sem depender de WhatsApp. O projeto é portfólio e aprendizado e
também um produto para cobrar mensalidade de vários comércios, então o painel
precisa funcionar para qualquer comércio, não só para o Ponto Frio.

## Objetivos

1. O cliente monta o pedido conversando; o sistema guarda itens, quantidades,
   dados de entrega e pagamento.
2. O total é sempre calculado pelo código, a partir dos preços do banco.
3. O cliente confirma o pedido com um botão. Confirmar é uma ação do sistema,
   nunca uma "decisão" do modelo.
4. O dono vê os pedidos confirmados em `/pedidos/`, com aviso sonoro e
   atualização automática, e avança o status de cada um.
5. Um pedido confirmado nunca se perde, mesmo com Ollama ou rede com problema.

## Não-objetivos (por enquanto)

- Notificação fora do navegador (Telegram, WhatsApp oficial, e-mail). O ponto
  de encaixe é a view que confirma o pedido; fica para depois.
- Pagamento online, taxa de entrega, estoque, cupom.
- Cliente acompanhar o status do pedido.
- Vários comércios no mesmo sistema (multi-loja).
- RAG/LangChain e rodar na nuvem (próximas etapas do projeto).

## Anti-objetivos (falha mesmo que "funcione")

- O Llama inventar item, preço ou total que acabe no pedido.
- Pedido ser confirmado sem o cliente apertar o botão.
- Usar automação não oficial do WhatsApp.

## Restrições

- Django (projeto `config`, app `chatbot`), SQLite, Llama 3.2 via Ollama local,
  modelo pequeno: saída estruturada precisa ser validada e pode falhar.
- Interface em português do Brasil; fuso America/Sao_Paulo.
- O Higor quer entender cada parte: entregar em passos pequenos, com commits
  convencionais e testes (`manage.py test chatbot`, Ollama sempre mockado).

## Abordagens consideradas

Como avisar o dono (o Higor escolheu a opção 1):

1. **Painel no próprio Django** (escolhida): grátis, sem terceiros, funciona no
   navegador do celular; só avisa com a página aberta.
2. Telegram bot: aviso com navegador fechado, mas exige instalar o Telegram.
   Fica como passo futuro.
3. WhatsApp oficial (Meta Cloud API) ou link `wa.me`: descartados por agora
   (API exige conta/número/modelo aprovado; `wa.me` depende do cliente enviar).
   Automação não oficial: descartada (risco de banimento).

## Desenho

### Dados (`chatbot/models.py`)

`Pedido`
- `conversa` (FK para `Conversa`, `related_name='pedidos'`)
- `status`: `rascunho`, `novo`, `em_preparo`, `a_caminho` (entrega) / `pronto`
  (retirada), `entregue`, `cancelado`
- `nome_cliente`, `telefone`, `tipo` (`entrega`|`retirada`), `endereco`,
  `pagamento` (`dinheiro`|`pix`|`cartao`), `observacao`
- `criado_em`, `confirmado_em` (nulo no rascunho), `atualizado_em`
- Regra: no máximo um `rascunho` por conversa. Quando o rascunho é confirmado,
  a próxima fala do cliente cria um rascunho novo.
- `total` é propriedade calculada somando os itens.

`ItemPedido`
- `pedido` (FK), `produto` (FK, `SET_NULL`), `nome` e `preco_unitario`
  (cópias gravadas no momento, para o pedido não mudar se o preço mudar),
  `quantidade` (inteiro positivo).

Os dois entram no admin do Django (leitura dos itens em inline).

### Montando o pedido pelo chat (`chatbot/pedido.py` e `ollama.py`)

A cada mensagem, a chamada ao Ollama usa saída estruturada (`format` com JSON
Schema) e devolve:
`{resposta, itens:[{produto_id, quantidade}], nome_cliente, telefone, tipo,
endereco, pagamento, observacao}` — o estado completo do pedido até aqui.

O código então:
1. valida cada `produto_id` contra os produtos disponíveis e a quantidade
   (1 a 20, por exemplo); item inválido é descartado;
2. grava o rascunho (substitui os itens do rascunho pelos válidos);
3. calcula o total;
4. responde ao navegador com `{resposta, titulo, pedido: {itens, total,
   completo, faltando}}`, onde o resumo é montado pelo código, nunca copiado
   do texto do modelo.

Se o JSON vier inválido, tenta uma vez de novo; se falhar de novo, devolve a
resposta de erro amigável já usada hoje (`OllamaError`), sem alterar o rascunho.

O prompt de sistema passa a pedir, nesta ordem: itens, nome e telefone,
entrega ou retirada (e endereço), forma de pagamento, observação opcional.
O cardápio no prompt ganha o `id` de cada produto.

### Confirmação

Quando o rascunho está completo (pelo menos 1 item; nome; telefone; se entrega,
endereço; pagamento), a tela do chat mostra um cartão de resumo com o total e o
botão **Confirmar pedido**. O clique faz `POST /conversas/<id>/pedido/confirmar/`,
que reconfere tudo no servidor, muda `rascunho` para `novo`, grava
`confirmado_em` e devolve o número do pedido, mostrado ao cliente.
Esta view é o único lugar onde um futuro aviso (Telegram etc.) será chamado.

### Painel do dono (`/pedidos/`)

- Acesso: login (`django.contrib.auth`, página `/entrar/`) e usuário `is_staff`.
  O dono é criado pelo admin. O chat do cliente continua público.
- Lista só pedidos com status diferente de `rascunho`: ativos em cartões
  (número, hora, itens, total, tipo, endereço, pagamento, observação, telefone),
  mais antigos primeiro; abaixo, "finalizados hoje".
- Cada cartão tem o botão do próximo passo
  (`novo → em_preparo → a_caminho/pronto → entregue`) e "Cancelar". As
  transições são validadas no servidor (`POST /pedidos/<id>/status/`).
- Atualização automática: o navegador pede o HTML da lista a cada ~5 s
  (`GET /pedidos/lista/`) e troca o conteúdo. Se aparece um pedido `novo` que
  não existia, toca um som e destaca o cartão. Como os navegadores só liberam
  áudio depois de um clique, a página tem o botão "Ativar som".

## Ordem de entrega (cada passo termina com testes e commit)

1. Models `Pedido` e `ItemPedido`, migração e admin.
2. Saída estruturada do Ollama, validação, rascunho e resumo no chat.
3. Botão Confirmar e view de confirmação.
4. Login e painel `/pedidos/`: lista, status e polling com som.
5. Atualizar README e testes que faltarem.

## Pontos que são decisões minhas (para o Higor revisar)

- Confirmar por botão, não por frase do cliente.
- Dados pedidos: nome, telefone, entrega/retirada, endereço, pagamento,
  observação. Sem troco, sem taxa de entrega.
- Atualização por polling de 5 s (mais simples que WebSocket para o tamanho do
  projeto).
- Limite de 20 por item.
- Painel com login `is_staff`, reaproveitando o login do Django.

## Problema já existente (fora deste escopo, mas importante)

A barra lateral do chat lista **todas** as conversas do banco para qualquer
visitante, e agora elas passarão a conter nome, telefone e endereço. Antes de
colocar o chatbot na internet com clientes reais, cada visitante precisa ver só
a própria conversa (por exemplo, guardando o id da conversa na sessão).

## Fica para quem constrói

Texto exato do prompt, aparência do cartão de resumo e do painel, escolha do
som, nomes de funções e testes.
