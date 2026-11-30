from .models import Produto


def montar_cardapio():
    """Gera o texto do cardápio com os produtos disponíveis agora."""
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
        linhas.append(f'- {p.nome}{descricao}: R$ {preco}')
    return '\n'.join(linhas)