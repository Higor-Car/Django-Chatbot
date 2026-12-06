from decimal import Decimal

from django.db import models
from django.db.models import Q


class Conversa(models.Model):
    titulo = models.CharField(max_length=100, default='Nova conversa')
    criada_em = models.DateTimeField(auto_now_add=True)
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-atualizada_em']

    def __str__(self):
        return self.titulo


class Mensagem(models.Model):
    class Papel(models.TextChoices):
        USUARIO = 'user', 'Usuário'
        ASSISTENTE = 'assistant', 'Assistente'

    conversa = models.ForeignKey(Conversa, on_delete=models.CASCADE, related_name='mensagens')
    papel = models.CharField(max_length=10, choices=Papel.choices)
    conteudo = models.TextField()
    criada_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['criada_em', 'id']
        verbose_name_plural = 'mensagens'

    def __str__(self):
        return f'{self.get_papel_display()}: {self.conteudo[:50]}'

class Produto(models.Model):
    class Categoria(models.TextChoices):
        COMIDA = 'comida', 'Comida'
        BEBIDA = 'bebida', 'Bebida'

    nome = models.CharField(max_length=100)
    descricao = models.CharField(max_length=200, blank=True)  # ex.: "porção 500g"
    categoria = models.CharField(max_length=10, choices=Categoria.choices)
    preco = models.DecimalField(max_digits=8, decimal_places=2)
    disponivel = models.BooleanField(default=True)

    class Meta:
        ordering = ['categoria', 'nome']

    def __str__(self):
        return f'{self.nome} (R$ {self.preco})'


class Pedido(models.Model):
    class Status(models.TextChoices):
        RASCUNHO = 'rascunho', 'Rascunho'
        NOVO = 'novo', 'Novo'
        EM_PREPARO = 'em_preparo', 'Em preparo'
        A_CAMINHO = 'a_caminho', 'A caminho'
        PRONTO = 'pronto', 'Pronto para retirada'
        ENTREGUE = 'entregue', 'Entregue'
        CANCELADO = 'cancelado', 'Cancelado'

    class Tipo(models.TextChoices):
        ENTREGA = 'entrega', 'Entrega'
        RETIRADA = 'retirada', 'Retirada'

    class Pagamento(models.TextChoices):
        DINHEIRO = 'dinheiro', 'Dinheiro'
        PIX = 'pix', 'Pix'
        CARTAO = 'cartao', 'Cartão'

    conversa = models.ForeignKey(Conversa, on_delete=models.CASCADE, related_name='pedidos')
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.RASCUNHO)
    nome_cliente = models.CharField(max_length=100, blank=True)
    telefone = models.CharField(max_length=20, blank=True)
    tipo = models.CharField(max_length=10, choices=Tipo.choices, blank=True)
    endereco = models.CharField(max_length=200, blank=True)
    pagamento = models.CharField(max_length=10, choices=Pagamento.choices, blank=True)
    observacao = models.CharField(max_length=200, blank=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    confirmado_em = models.DateTimeField(null=True, blank=True)  # nulo enquanto for rascunho
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-criado_em']
        constraints = [
            # Regra no banco: no máximo UM rascunho por conversa.
            # Pedidos confirmados (outros status) podem ser vários.
            models.UniqueConstraint(
                fields=['conversa'],
                condition=Q(status='rascunho'),
                name='um_rascunho_por_conversa',
            ),
        ]

    def __str__(self):
        return f'Pedido #{self.pk}'

    @property
    def total(self):
        # O total nunca é guardado: é sempre recalculado a partir dos itens.
        return sum((item.subtotal for item in self.itens.all()), Decimal('0'))


class ItemPedido(models.Model):
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name='itens')
    # SET_NULL: se o produto for apagado do cardápio, o pedido antigo continua existindo.
    produto = models.ForeignKey(Produto, null=True, blank=True, on_delete=models.SET_NULL)
    # Cópias gravadas na hora do pedido, para ele não mudar se o preço mudar depois.
    nome = models.CharField(max_length=100)
    preco_unitario = models.DecimalField(max_digits=8, decimal_places=2)
    quantidade = models.PositiveSmallIntegerField()

    def __str__(self):
        return f'{self.quantidade}x {self.nome}'

    @property
    def subtotal(self):
        return self.preco_unitario * self.quantidade
