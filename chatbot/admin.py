from django.contrib import admin
from .models import Conversa, ItemPedido, Mensagem, Pedido, Produto


class MensagemInline(admin.TabularInline):
    model = Mensagem
    extra = 0
    readonly_fields = ['papel', 'conteudo', 'criada_em']


@admin.register(Conversa)
class ConversaAdmin(admin.ModelAdmin):
    list_display = ['titulo', 'criada_em', 'atualizada_em']
    search_fields = ['titulo']
    inlines = [MensagemInline]


@admin.register(Mensagem)
class MensagemAdmin(admin.ModelAdmin):
    list_display = ['conversa', 'papel', 'conteudo', 'criada_em']
    list_filter = ['papel']
    search_fields = ['conteudo']

@admin.register(Produto)
class ProdutoAdmin(admin.ModelAdmin):
    list_display = ('nome', 'categoria', 'preco', 'disponivel')
    list_filter = ('categoria', 'disponivel')
    list_editable = ('preco', 'disponivel')


class ItemPedidoInline(admin.TabularInline):
    model = ItemPedido
    extra = 0


@admin.register(Pedido)
class PedidoAdmin(admin.ModelAdmin):
    list_display = ('id', 'status', 'tipo', 'nome_cliente', 'confirmado_em')
    list_filter = ('status', 'tipo')
    inlines = [ItemPedidoInline]
