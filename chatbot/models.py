from django.db import models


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
