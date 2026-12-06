from .models import Produto


def montar_cardapio(com_ids=False):
    """Gera o texto do cardápio com os produtos disponíveis agora.

    Os ids ficam de fora por padrão: o modelo pequeno se confundia e copiava `[2]` para a resposta.
    """
    produtos = Produto.objects.filter(disponivel=True)  # indisponível nem entra
    if not produtos:
        return 'Nenhum item está disponível no momento.'

    linhas = ['CARDÁPIO DE HOJE (ofereça somente estes itens, com estes preços):']
    categoria_atual = None
    for p in produtos:
        if p.categoria != categoria_atual:  # mudou de categoria: novo título
            categoria_atual = p.categoria
            linhas.append(f'\n{p.get_categoria_display().upper()}:')
        preco = f'{p.preco:.2f}'.replace('.', ',')
        descricao = f' ({p.descricao})' if p.descricao else ''
        marca_id = f'[{p.pk}] ' if com_ids else ''
        linhas.append(f'- {marca_id}{p.nome}{descricao}: R$ {preco}')
    return '\n'.join(linhas)