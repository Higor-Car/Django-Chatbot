from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .models import Conversa, Mensagem, Pedido
from .ollama import OllamaError, extrair_pedido, gerar_fala
from .pedido import (
    PedidoIncompleto, aplicar_estado, confirmar, descrever_rascunho,
    formatar_reais, instrucao_conversa, obter_rascunho, resumo,pergunta_pronta, pergunta_qual, eh_pergunta
)

TAMANHO_MAXIMO_MENSAGEM = 4000


def chat(request, conversa_id=None):
    conversa = get_object_or_404(Conversa, pk=conversa_id) if conversa_id else None
    # Só LÊ o rascunho (não usa obter_rascunho): abrir a página não deve criar pedido no banco.
    rascunho = conversa.pedidos.filter(status=Pedido.Status.RASCUNHO).first() if conversa else None
    return render(request, 'chatbot/chat.html', {
        'conversas': Conversa.objects.all(),
        'conversa': conversa,
        'mensagens': conversa.mensagens.all() if conversa else [],
        'modelo': settings.OLLAMA_MODEL,
        'resumo_pedido': resumo(rascunho) if rascunho else None,
    })


@require_POST
def nova_conversa(request):
    return redirect('chatbot:conversa', conversa_id=Conversa.objects.create().pk)


def _quer_json(request):
    return 'application/json' in request.headers.get('Accept', '')


@require_POST
def excluir_conversa(request, conversa_id):
    get_object_or_404(Conversa, pk=conversa_id).delete()
    if _quer_json(request):
        return JsonResponse({'ok': True})
    return redirect('chatbot:inicio')


@require_POST
def renomear_conversa(request, conversa_id):
    conversa = get_object_or_404(Conversa, pk=conversa_id)
    titulo = request.POST.get('titulo', '').strip()
    if not titulo:
        return JsonResponse({'erro': 'O nome não pode ficar vazio.'}, status=400)
    conversa.titulo = titulo[:100]
    conversa.save(update_fields=['titulo'])  # renomear não deve mudar a ordem da lista
    return JsonResponse({'titulo': conversa.titulo})


@require_POST
def enviar_mensagem(request, conversa_id):
    conversa = get_object_or_404(Conversa, pk=conversa_id)
    texto = request.POST.get('mensagem', '').strip()

    if not texto:
        return JsonResponse({'erro': 'Digite uma mensagem.'}, status=400)
    if len(texto) > TAMANHO_MAXIMO_MENSAGEM:
        return JsonResponse(
            {'erro': f'A mensagem pode ter no máximo {TAMANHO_MAXIMO_MENSAGEM} caracteres.'},
            status=400,
        )

    # Últimas mensagens da conversa como contexto, na ordem cronológica.
    anteriores = list(conversa.mensagens.order_by('-criada_em', '-id')[:settings.CHATBOT_HISTORY_LIMIT])
    historico = [{'role': m.papel, 'content': m.conteudo} for m in reversed(anteriores)]
    historico.append({'role': 'user', 'content': texto})

    # Tudo que o CLIENTE escreveu na conversa: a prova de que ele disse o que o modelo anotou.
    falas_cliente = '\n'.join(
        [*conversa.mensagens.filter(papel=Mensagem.Papel.USUARIO).values_list('conteudo', flat=True), texto]
    )
    rascunho = obter_rascunho(conversa)

    try:
        # Chamada 1: o modelo só EXTRAI os dados do pedido; o código valida e grava no rascunho.
        dados = extrair_pedido(historico, descrever_rascunho(rascunho))
        aplicar_estado(rascunho, dados, falas_cliente)
        # Chamada 2: o modelo só ESCREVE a fala; o próximo passo quem decide é o código.
        resposta = pergunta_qual(rascunho,texto) or pergunta_pronta(rascunho)
        if eh_pergunta(texto) and not pergunta_qual(rascunho, texto):
            duvida = gerar_fala(historico,proximo_passo='Responda só à dúvida do cliente usando o cardápio. Não faça perguntas.')
            resposta = f'{duvida} {resposta}'
    except OllamaError as erro:
        # As mensagens não são salvas: o usuário pode simplesmente reenviar a mesma mensagem.
        return JsonResponse({'erro': str(erro)}, status=503)

    with transaction.atomic():
        Mensagem.objects.create(conversa=conversa, papel=Mensagem.Papel.USUARIO, conteudo=texto)
        Mensagem.objects.create(conversa=conversa, papel=Mensagem.Papel.ASSISTENTE, conteudo=resposta)
        if not anteriores:
            conversa.titulo = texto[:50] + ('…' if len(texto) > 50 else '')
        conversa.save()  # atualiza `atualizada_em` para a conversa subir na lista

    return JsonResponse({'resposta': resposta, 'titulo': conversa.titulo, 'pedido': resumo(rascunho)})


@require_POST
def confirmar_pedido(request, conversa_id):
    """Confirmar é uma ação do SISTEMA, disparada pelo botão do cliente: o modelo nunca confirma."""
    conversa = get_object_or_404(Conversa, pk=conversa_id)
    rascunho = obter_rascunho(conversa)
    try:
        confirmar(rascunho)  # reconfere tudo no servidor; sem chamar o Ollama
    except PedidoIncompleto as erro:
        return JsonResponse(
            {'erro': f'Seu pedido ainda não está completo: {", ".join(erro.faltando)}.'},
            status=400,
        )

    total = formatar_reais(rascunho.total)
    resposta = f'Pedido #{rascunho.pk} confirmado! Total: {total}. Já avisamos o Ponto Frio.'
    Mensagem.objects.create(conversa=conversa, papel=Mensagem.Papel.ASSISTENTE, conteudo=resposta)
    return JsonResponse({'resposta': resposta, 'numero': rascunho.pk, 'total': total})
