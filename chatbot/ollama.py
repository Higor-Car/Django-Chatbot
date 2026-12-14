"""Cliente mínimo para a API do Ollama (https://ollama.com), usando só a biblioteca padrão."""

import json
import re
import urllib.error
import urllib.request
from .cardapio import montar_cardapio
from django.conf import settings


class OllamaError(Exception):
    """Erro com mensagem amigável para mostrar ao usuário."""


# Duas chamadas, cada uma com UM trabalho (um modelo pequeno erra quando faz os dois juntos):
#   1) extrair_pedido: lê a conversa e devolve só os DADOS do pedido, em JSON (temperatura 0);
#   2) gerar_fala: escreve a resposta simpática ao cliente, seguindo o "PRÓXIMO PASSO" que o código manda.
# O código valida a extração (pedido.py) e decide qual é o próximo passo; o modelo só escreve a fala.

# O "contrato" da extração: o Ollama usa este esquema (parâmetro `format`) para forçar o formato.
ESQUEMA_EXTRACAO = {
    'type': 'object',
    'properties': {
        'itens': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'produto': {'type': 'string'},  # o NOME do item do cardápio (o código acha o produto)
                    'quantidade': {'type': 'integer'},
                },
                'required': ['produto', 'quantidade'],
            },
        },
        'nome_cliente': {'type': 'string'},
        'telefone': {'type': 'string'},
        'tipo': {'type': 'string', 'enum': ['', 'entrega', 'retirada']},
        'endereco': {'type': 'string'},
        'pagamento': {'type': 'string', 'enum': ['', 'dinheiro', 'pix', 'cartao']},
        'observacao': {'type': 'string'},
    },
    'required': ['itens', 'nome_cliente', 'telefone', 'tipo', 'endereco', 'pagamento', 'observacao'],
}

CAMPOS_TEXTO = ('nome_cliente', 'telefone', 'tipo', 'endereco', 'pagamento', 'observacao')
ERRO_RESPOSTA_INVALIDA = 'O modelo devolveu uma resposta inválida. Tente de novo.'


def _chamar_ollama(payload):
    """Faz a chamada HTTP e devolve o texto do campo message.content."""
    requisicao = urllib.request.Request(
        f"{settings.OLLAMA_URL.rstrip('/')}/api/chat",
        data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json'},
        method='POST',
    )

    try:
        with urllib.request.urlopen(requisicao, timeout=settings.OLLAMA_TIMEOUT) as resposta:
            dados = json.loads(resposta.read().decode('utf-8'))
    except urllib.error.HTTPError as erro:
        if erro.code == 404:
            raise OllamaError(
                f'O modelo "{settings.OLLAMA_MODEL}" não foi encontrado. '
                f'Rode no terminal: ollama pull {settings.OLLAMA_MODEL}'
            ) from erro
        raise OllamaError(f'O Ollama respondeu com erro {erro.code}.') from erro
    except urllib.error.URLError as erro:
        raise OllamaError(
            'Não consegui falar com o Ollama. Verifique se ele está instalado e aberto '
            f'(endereço configurado: {settings.OLLAMA_URL}).'
        ) from erro
    except TimeoutError as erro:
        raise OllamaError('O modelo demorou demais para responder. Tente de novo.') from erro

    return (dados.get('message') or {}).get('content', '')


def _interpretar_extracao(conteudo):
    """Texto do modelo -> dict padronizado, ou None se não for um JSON (objeto) utilizável."""
    try:
        dados = json.loads(conteudo)
    except (TypeError, ValueError):
        return None
    if not isinstance(dados, dict):
        return None

    itens = dados.get('itens')
    extracao = {'itens': itens if isinstance(itens, list) else []}
    for campo in CAMPOS_TEXTO:
        valor = dados.get(campo)
        extracao[campo] = valor if isinstance(valor, str) else ''
    return extracao


def _montar_system(prompt, rascunho_texto='', proximo_passo=''):
    system = f'{prompt}\n\n{montar_cardapio()}'
    if rascunho_texto:
        system += f'\n\n{rascunho_texto}'
    if proximo_passo:
        system += f'\n\nPRÓXIMO PASSO: {proximo_passo}'
    return system


def extrair_pedido(mensagens, rascunho_texto=''):
    """Chamada 1: lê a conversa e devolve os dados do pedido (itens e campos), sem conversar.

    `mensagens` é uma lista de dicts {'role': 'user'|'assistant', 'content': '...'}.
    `rascunho_texto` descreve o pedido atual, para o modelo saber o que já foi anotado.
    Um modelo pequeno às vezes erra o formato: por isso há UMA nova tentativa antes de desistir.
    """
    payload = {
        'model': settings.OLLAMA_MODEL,
        'messages': [
            {'role': 'system', 'content': _montar_system(settings.CHATBOT_EXTRACAO_PROMPT, rascunho_texto)},
            *mensagens,
        ],
        'stream': False,
        'format': ESQUEMA_EXTRACAO,
        'options': {'temperature': 0},  # estável: o mesmo pedido gera a mesma anotação
    }
    for _tentativa in range(2):
        extracao = _interpretar_extracao(_chamar_ollama(payload))
        if extracao is not None:
            return extracao
    raise OllamaError(ERRO_RESPOSTA_INVALIDA)


def gerar_fala(mensagens, rascunho_texto='', proximo_passo=''):
    """Chamada 2: escreve a resposta ao cliente (texto livre), seguindo o PRÓXIMO PASSO dado pelo código."""
    payload = {
        'model': settings.OLLAMA_MODEL,
        'messages': [
            {'role': 'system', 'content': _montar_system(settings.CHATBOT_SYSTEM_PROMPT, rascunho_texto, proximo_passo)},
            *mensagens,
        ],
        'stream': False,
    }
    conteudo = (_chamar_ollama(payload) or '').strip()
    # O modelo às vezes copia o rótulo interno do prompt para a resposta; ele nunca deve chegar ao cliente.
    conteudo = re.sub(r'\s*PR[ÓO]XIMO PASSO\s*:?\s*', ' ', conteudo, flags=re.IGNORECASE).strip()
    if not conteudo:
        raise OllamaError('O modelo devolveu uma resposta vazia.')
    return conteudo

