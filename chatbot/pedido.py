"""Regras do pedido: tudo que decide o que vale ou não fica aqui, em código.

O modelo de IA (Llama) só *sugere* um estado do pedido. Este módulo valida
a sugestão, grava o rascunho e calcula o total. O Llama nunca decide preço,
total nem confirmação.
"""

import re
import unicodedata
from collections import Counter
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .models import ItemPedido, Pedido, Produto

LIMITE_QUANTIDADE = 20
MINIMO_DIGITOS_TELEFONE = 10


class PedidoIncompleto(Exception):
    """O pedido não pode ser confirmado; `faltando` diz o que impede."""

    def __init__(self, faltando):
        self.faltando = list(faltando)
        super().__init__(', '.join(self.faltando))

PALAVRAS_PERGUNTA = {'tem', 'qual', 'quanto', 'quais'}

def eh_pergunta(texto):
    return '?' in texto or any(p in PALAVRAS_PERGUNTA for p in _palavras(texto))

def formatar_reais(valor):
    """Decimal('1234.5') -> 'R$ 1.234,50'."""
    texto = f'{valor:,.2f}'  # 1,234.50 (formato americano)
    return 'R$ ' + texto.replace(',', 'X').replace('.', ',').replace('X', '.')


def obter_rascunho(conversa):
    """Devolve o rascunho aberto da conversa, ou cria um se não houver."""
    # get_or_create junto com a regra "um rascunho por conversa" do banco:
    # mesmo com duas mensagens ao mesmo tempo, só um rascunho existe.
    rascunho, _ = Pedido.objects.get_or_create(conversa=conversa, status=Pedido.Status.RASCUNHO)
    return rascunho


# --- Validação do que o modelo sugere --------------------------------------

def _inteiro(valor):
    """Aceita 2 ou '2'; recusa True/False, None, 'dois'. Devolve int ou None."""
    if isinstance(valor, bool):
        return None  # em Python, True é um int; não queremos isso aqui
    if isinstance(valor, int):
        return valor
    if isinstance(valor, str) and valor.strip().isdigit():
        return int(valor.strip())
    return None


def _quantidade(valor):
    numero = _inteiro(valor)
    if numero is None or not 1 <= numero <= LIMITE_QUANTIDADE:
        return None
    return numero


def _texto(valor, tamanho):
    if not isinstance(valor, str):
        return ''
    return valor.strip()[:tamanho]


PALAVRAS_SEM_VALOR = {'com', 'sem', 'das', 'dos', 'uma', 'uns'}


def _palavras_do_nome(nome):
    """Palavras que identificam um produto (sem 'de', 'com' etc.)."""
    return {w for w in _palavras(nome) if len(w) >= 3 and w not in PALAVRAS_SEM_VALOR}


def _produto_citado(produto, todos, falas_norm):
    """O cliente citou este produto? Usa as palavras que o distinguem dos outros.

    'espeto' está em 3 produtos, então "quero 2 espetos" não diz qual deles; já 'carne',
    'frango' e 'almondega' aparecem em um só. Se o produto não tem palavra exclusiva
    (ex.: 'Pepsi', que divide 'pepsi' com 'Pepsi Black'), vale qualquer palavra dele.
    """
    minhas = _palavras_do_nome(produto.nome)
    uso = Counter(w for p in todos for w in _palavras_do_nome(p.nome))
    chave = {w for w in minhas if uso[w] == 1} or minhas
    # \b + palavra: aceita plural e variações ("almondegas"), mas não 'cola' dentro de 'escola'.
    return any(re.search(r'\b' + re.escape(w), falas_norm) for w in chave)


def _resolver_produto(bruto, todos):
    """Acha o produto do item sugerido: pelo `produto_id` ou pelo NOME que o modelo copiou do cardápio."""
    produto_id = _inteiro(bruto.get('produto_id'))
    if produto_id is not None:
        return next((p for p in todos if p.pk == produto_id), None)

    nome = bruto.get('produto')
    if not isinstance(nome, str) or not nome.strip():
        return None
    alvo = _normalizar(nome).strip()
    for produto in todos:
        if _normalizar(produto.nome) == alvo:
            return produto  # nome igual ao do cardápio
    # Nome aproximado ("pepsi", "coca"): só vale se der exatamente UM produto; senão é ambíguo.
    candidatos = [p for p in todos if _produto_citado(p, todos, alvo)]
    return candidatos[0] if len(candidatos) == 1 else None


def _itens_validos(itens_sugeridos, falas_cliente=None):
    """{produto: quantidade} só com o que existe, está disponível, tem quantidade válida
    e (se `falas_cliente` for dado) foi citado pelo cliente."""
    todos = list(Produto.objects.filter(disponivel=True))
    falas_norm = _normalizar(falas_cliente) if falas_cliente is not None else None

    somados = {}  # dict mantém a ordem de inserção
    for bruto in itens_sugeridos:
        if not isinstance(bruto, dict):
            continue
        quantidade = _quantidade(bruto.get('quantidade'))
        produto = _resolver_produto(bruto, todos)
        if quantidade is None or produto is None:
            continue
        if falas_norm is not None and not _produto_citado(produto, todos, falas_norm):
            continue  # o modelo acrescentou um item que o cliente não pediu
        somados[produto] = min(somados.get(produto, 0) + quantidade, LIMITE_QUANTIDADE)
    return somados

def opcoes(palavra):
    produtos = Produto.objects.filter(disponivel=True)
    return [p.nome for p in produtos if palavra in _normalizar(p.nome)]

def pergunta_qual(pedido,texto):
    pediu = 'espeto' in _normalizar(texto)
    anotou = any('espeto' in _normalizar(i.nome) for i in pedido.itens.all())
    if pediu and not anotou:
        return f'Temos {", ".join(opcoes('espeto'))}. Qual vai ser?'
    return ''

# --- Trava contra dado inventado ----------------------------------------------
# Um modelo pequeno às vezes "completa" o JSON com valores que o cliente nunca disse
# (ex.: tipo 'entrega', pagamento 'dinheiro'). Esses valores têm formato válido, então a
# validação comum não pega. Por isso cada campo só é aceito se as FALAS DO CLIENTE
# mostram que ele realmente disse aquilo.

PALAVRAS_TIPO = {
    'entrega': ('entreg', 'delivery', 'levar', 'levem', 'trazer', 'traz', 'mandar', 'enviar'),
    'retirada': ('retir', 'busc', 'peg', 'no local'),
}
PALAVRAS_PAGAMENTO = {
    'dinheiro': ('dinheiro', 'especie', 'troco'),
    'pix': ('pix',),
    'cartao': ('cart', 'credito', 'debito', 'maquininha'),
}


def _normalizar(texto):
    """Minúsculas e sem acento: 'Cartão' -> 'cartao'."""
    decomposto = unicodedata.normalize('NFD', texto.lower())
    return ''.join(c for c in decomposto if unicodedata.category(c) != 'Mn')


def _palavras(texto):
    return re.findall(r'[a-z0-9]+', _normalizar(texto))


def _tem_evidencia(campo, valor, falas):
    """O cliente realmente disse isto? Compara o valor sugerido com as falas dele."""
    falas_norm = _normalizar(falas)
    if campo == 'nome_cliente':
        nomes = re.findall(r'[a-z]+', _normalizar(valor))
        return bool(nomes) and nomes[0] in _palavras(falas)  # o primeiro nome tem de aparecer
    if campo == 'telefone':
        digitos = re.sub(r'\D', '', valor)
        return bool(digitos) and digitos in re.sub(r'\D', '', falas)
    if campo == 'tipo':
        return any(chave in falas_norm for chave in PALAVRAS_TIPO[valor])
    if campo == 'pagamento':
        return any(chave in falas_norm for chave in PALAVRAS_PAGAMENTO[valor])
    # endereco e observacao são texto livre: pelo menos metade das palavras tem de aparecer nas falas.
    palavras = [w for w in _palavras(valor) if len(w) >= 3 or w.isdigit()]
    if not palavras:
        return False
    ditas = set(_palavras(falas))
    return sum(w in ditas for w in palavras) * 2 >= len(palavras)


def aplicar_estado(pedido, estado, falas_cliente=None):
    """Grava no rascunho o estado sugerido pelo modelo, depois de validar tudo.

    `falas_cliente` é o texto de tudo que o CLIENTE escreveu na conversa. Com ele, só entra no
    pedido o que o cliente de fato disse (veja a trava acima). Sem ele (None), não há essa conferência.
    """
    def aceito(campo, valor):
        return falas_cliente is None or _tem_evidencia(campo, valor, falas_cliente)

    with transaction.atomic():
        # Campo vazio, inválido ou sem evidência NÃO apaga o que já estava guardado.
        nome = _texto(estado.get('nome_cliente'), 100)
        if nome and aceito('nome_cliente', nome):
            pedido.nome_cliente = nome

        telefone = estado.get('telefone')
        if isinstance(telefone, int) and not isinstance(telefone, bool):
            telefone = str(telefone)
        digitos = re.sub(r'\D', '', telefone)[:20] if isinstance(telefone, str) else ''
        if digitos and aceito('telefone', digitos):
            pedido.telefone = digitos

        tipo = estado.get('tipo')
        if tipo in Pedido.Tipo.values and aceito('tipo', tipo):
            pedido.tipo = tipo
        pagamento = estado.get('pagamento')
        if pagamento in Pedido.Pagamento.values and aceito('pagamento', pagamento):
            pedido.pagamento = pagamento

        endereco = _texto(estado.get('endereco'), 200)
        if endereco and aceito('endereco', endereco):
            pedido.endereco = endereco
        observacao = _texto(estado.get('observacao'), 200)
        if observacao and aceito('observacao', observacao):
            pedido.observacao = observacao
        pedido.save()

        # A lista de itens do modelo SUBSTITUI a anterior (ele manda o pedido inteiro
        # a cada mensagem). Sem a chave 'itens', os itens não são mexidos.
        itens_sugeridos = estado.get('itens')
        if isinstance(itens_sugeridos, list):
            validos = _itens_validos(itens_sugeridos, falas_cliente)
            if validos:
                pedido.itens.all().delete()
                for produto, quantidade in validos.items():
                    ItemPedido.objects.create(
                        pedido=pedido, produto=produto, nome=produto.nome,
                        preco_unitario=produto.preco, quantidade=quantidade,
                    )


# --- O que falta, resumo e texto para o modelo ------------------------------

def faltando(pedido):
    """Lista, em ordem, o que ainda falta para o pedido poder ser confirmado."""
    falta = []
    if not pedido.itens.exists():
        falta.append('itens do pedido')
    if not pedido.nome_cliente:
        falta.append('seu nome')
    if len(pedido.telefone) < MINIMO_DIGITOS_TELEFONE:
        falta.append('telefone')
    if not pedido.tipo:
        falta.append('entrega ou retirada')
    if pedido.tipo == Pedido.Tipo.ENTREGA and not pedido.endereco:
        falta.append('endereço')
    if not pedido.pagamento:
        falta.append('forma de pagamento')
    return falta

PERGUNTAS_PRONTAS = {
    'itens do pedido': 'O que você gostaria de pedir?',
    'seu nome': 'Qual seu nome?',
    'telefone': 'Qual seu número de telefone?',
    'entrega ou retirada': 'Vai ser entrega ou retirada?',
    'endereço': 'Qual é o endereço da entrega?',
    'forma de pagamento': 'Qual a forma de pagamento?',
}

def pergunta_pronta(pedido):
    falta = faltando(pedido)

    if not falta:
        return'Quer mais alguma coisa? Se não, confira o resumo e aperte "Confirmar pedido".'
    return PERGUNTAS_PRONTAS[falta[0]]


def instrucao_conversa(pedido):
    """O que o atendente deve fazer AGORA, decidido pelo código a partir do que falta no pedido.

    Vai no "PRÓXIMO PASSO" da chamada de conversa. O bloco `PEDIDO ATUAL` NÃO vai para essa
    chamada: o modelo o copiava para a resposta (com ids internos e tudo).
    """
    itens = [f'{i.quantidade} {i.nome}' for i in pedido.itens.all()]
    anotado = f'Já anotado: {", ".join(itens)}. ' if itens else ''
    falta = faltando(pedido)
    if not falta:
        return (f'{anotado}O pedido está completo. Diga ao cliente para conferir o resumo na tela '
                'e apertar o botão "Confirmar pedido". Não faça listas.')
    perguntas = {
        'itens do pedido': 'o que o cliente quer pedir do cardápio',
        'seu nome': 'o nome do cliente',
        'telefone': 'o telefone do cliente',
        'entrega ou retirada': 'se será entrega ou retirada',
        'endereço': 'o endereço de entrega',
        'forma de pagamento': 'a forma de pagamento (dinheiro, pix ou cartão)',
    }
    return (f'{anotado}Confirme em uma frase curta o que o cliente acabou de pedir e '
            f'pergunte apenas {perguntas[falta[0]]}. Não faça listas.')


def resumo(pedido):
    """Resumo do pedido para a tela, montado pelo código (nunca copiado do texto do modelo)."""
    falta = faltando(pedido)
    return {
        'id': pedido.pk,
        'itens': [
            {
                'nome': i.nome,
                'quantidade': i.quantidade,
                'preco_unitario': formatar_reais(i.preco_unitario),
                'subtotal': formatar_reais(i.subtotal),
            }
            for i in pedido.itens.all()
        ],
        'total': formatar_reais(pedido.total),
        'completo': not falta,
        'faltando': falta,
        'nome_cliente': pedido.nome_cliente,
        'telefone': pedido.telefone,
        'tipo': pedido.tipo,
        'endereco': pedido.endereco,
        'pagamento': pedido.pagamento,
        'observacao': pedido.observacao,
    }


def descrever_rascunho(pedido):
    """Texto que vai no prompt, para o modelo saber o que já foi pedido e informado."""
    itens = list(pedido.itens.all())
    dados = [
        ('Nome', pedido.nome_cliente), ('Telefone', pedido.telefone), ('Tipo', pedido.tipo),
        ('Endereço', pedido.endereco), ('Pagamento', pedido.pagamento), ('Observação', pedido.observacao),
    ]
    dados = [(rotulo, valor) for rotulo, valor in dados if valor]
    if not itens and not dados:
        return 'PEDIDO ATUAL: vazio.'

    linhas = ['PEDIDO ATUAL:']
    for i in itens:
        linhas.append(f'- {i.quantidade}x {i.nome}')
    if not itens:
        linhas.append('- (nenhum item ainda)')
    linhas.extend(f'{rotulo}: {valor}' for rotulo, valor in dados)
    return '\n'.join(linhas)


# --- Confirmação ------------------------------------------------------------

def confirmar(pedido):
    """Transforma o rascunho em pedido novo, ou levanta PedidoIncompleto com o motivo."""
    with transaction.atomic():
        falta = faltando(pedido)
        if falta:
            raise PedidoIncompleto(falta)

        # Item cujo produto saiu do cardápio (ou foi apagado) depois de entrar no rascunho.
        indisponiveis = [
            f'item indisponível: {i.nome}'
            for i in pedido.itens.select_related('produto')
            if i.produto is None or not i.produto.disponivel
        ]
        if indisponiveis:
            raise PedidoIncompleto(indisponiveis)

        # Os itens mantêm o preço que o cliente viu no resumo: não reprecificamos aqui.

        # UPDATE condicional: só muda se o banco AINDA vê o pedido como rascunho.
        # Se dois cliques chegarem juntos, só um deles altera uma linha.
        agora = timezone.now()
        alterados = Pedido.objects.filter(pk=pedido.pk, status=Pedido.Status.RASCUNHO).update(
            status=Pedido.Status.NOVO,
            confirmado_em=agora,
            atualizado_em=agora,  # update() não preenche o auto_now sozinho
        )
        if not alterados:
            raise PedidoIncompleto(['pedido já confirmado'])

    pedido.refresh_from_db()
