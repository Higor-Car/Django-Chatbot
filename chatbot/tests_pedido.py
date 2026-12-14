from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from .apoio_testes import SimulaOllama
from .cardapio import montar_cardapio
from .models import Conversa, ItemPedido, Mensagem, Pedido, Produto
from .ollama import OllamaError
from .pedido import (
    PedidoIncompleto, aplicar_estado, confirmar, descrever_rascunho,
    faltando, formatar_reais, instrucao_conversa, obter_rascunho, resumo,
)


class PedidoModelTests(TestCase):
    def setUp(self):
        self.conversa = Conversa.objects.create()

    def test_total_soma_subtotais(self):
        pedido = Pedido.objects.create(conversa=self.conversa)
        self.assertEqual(pedido.total, Decimal('0'))  # sem itens

        ItemPedido.objects.create(pedido=pedido, nome='Jantinha', preco_unitario=Decimal('10.00'), quantidade=2)
        ItemPedido.objects.create(pedido=pedido, nome='Refri', preco_unitario=Decimal('5.50'), quantidade=1)

        self.assertEqual(pedido.total, Decimal('25.50'))

    def test_so_um_rascunho_por_conversa(self):
        Pedido.objects.create(conversa=self.conversa)  # status padrão: rascunho

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Pedido.objects.create(conversa=self.conversa)

        # Um pedido já confirmado na mesma conversa é permitido.
        Pedido.objects.create(conversa=self.conversa, status=Pedido.Status.NOVO)
        self.assertEqual(self.conversa.pedidos.count(), 2)

    def test_item_guarda_copia_do_produto(self):
        produto = Produto.objects.create(nome='Jantinha', categoria='comida', preco=Decimal('12.50'))
        pedido = Pedido.objects.create(conversa=self.conversa)
        item = ItemPedido.objects.create(
            pedido=pedido, produto=produto, nome=produto.nome,
            preco_unitario=produto.preco, quantidade=1,
        )

        produto.delete()
        item.refresh_from_db()

        self.assertIsNone(item.produto)
        self.assertEqual(item.nome, 'Jantinha')
        self.assertEqual(item.preco_unitario, Decimal('12.50'))

    def test_admin_lista_pedidos(self):
        admin = get_user_model().objects.create_superuser('dono', 'dono@exemplo.com', 'senha-forte-123')
        self.client.force_login(admin)
        Pedido.objects.create(conversa=self.conversa)

        resposta = self.client.get(reverse('admin:chatbot_pedido_changelist'))

        self.assertEqual(resposta.status_code, 200)


def criar_produto(nome='Jantinha', preco='12.50', disponivel=True):
    return Produto.objects.create(
        nome=nome, categoria='comida', preco=Decimal(preco), disponivel=disponivel,
    )


def item(produto, quantidade=1):
    return {'produto_id': produto.pk, 'quantidade': quantidade}


def completar(pedido, produto):
    """Deixa o rascunho completo (retirada, pagamento por pix)."""
    aplicar_estado(pedido, {
        'itens': [item(produto)], 'nome_cliente': 'Ana', 'telefone': '64992366181',
        'tipo': 'retirada', 'pagamento': 'pix',
    })


class RegrasPedidoTests(TestCase):
    def setUp(self):
        self.conversa = Conversa.objects.create()
        self.pedido = obter_rascunho(self.conversa)

    def test_formatar_reais(self):
        self.assertEqual(formatar_reais(Decimal('25')), 'R$ 25,00')
        self.assertEqual(formatar_reais(Decimal('1234.5')), 'R$ 1.234,50')

    def test_aplicar_estado_grava_itens_com_copia_de_nome_e_preco(self):
        produto = criar_produto('Jantinha', '12.50')

        aplicar_estado(self.pedido, {'itens': [item(produto, 2)]})

        grava = self.pedido.itens.get()
        self.assertEqual(grava.nome, 'Jantinha')
        self.assertEqual(grava.preco_unitario, Decimal('12.50'))
        self.assertEqual(grava.quantidade, 2)
        self.assertEqual(resumo(self.pedido)['total'], 'R$ 25,00')

    def test_descarta_itens_invalidos(self):
        bom = criar_produto('Bom')
        fora = criar_produto('Fora do ar', disponivel=False)

        aplicar_estado(self.pedido, {'itens': [
            {'produto_id': 99999, 'quantidade': 1},   # não existe
            {'produto_id': fora.pk, 'quantidade': 1},  # indisponível
            {'produto_id': bom.pk, 'quantidade': 0},
            {'produto_id': bom.pk, 'quantidade': -1},
            {'produto_id': bom.pk, 'quantidade': 21},
            {'produto_id': bom.pk, 'quantidade': 'dois'},
            {'produto_id': bom.pk, 'quantidade': None},
            {'produto_id': bom.pk, 'quantidade': True},  # bool não conta como número
            {'produto_id': None, 'quantidade': 1},
            'isso nem é um dict',
        ]})

        self.assertEqual(resumo(self.pedido)['itens'], [])

    def test_aceita_numeros_como_texto(self):
        produto = criar_produto()

        aplicar_estado(self.pedido, {'itens': [{'produto_id': str(produto.pk), 'quantidade': '2'}]})

        self.assertEqual(self.pedido.itens.get().quantidade, 2)

    def test_itens_repetidos_somam_com_teto_de_20(self):
        produto = criar_produto()

        aplicar_estado(self.pedido, {'itens': [item(produto, 15), item(produto, 10)]})

        self.assertEqual(self.pedido.itens.get().quantidade, 20)

    def test_itens_do_modelo_substituem_os_anteriores(self):
        a, b = criar_produto('A'), criar_produto('B')

        aplicar_estado(self.pedido, {'itens': [item(a)]})
        aplicar_estado(self.pedido, {'itens': [item(b, 3)]})
        self.assertEqual([i.nome for i in self.pedido.itens.all()], ['B'])

        aplicar_estado(self.pedido, {'itens': []})
        self.assertEqual(self.pedido.itens.count(), 0)

    def test_estado_sem_a_chave_itens_nao_mexe_nos_itens(self):
        produto = criar_produto()
        aplicar_estado(self.pedido, {'itens': [item(produto)]})

        aplicar_estado(self.pedido, {'nome_cliente': 'Ana'})

        self.assertEqual(self.pedido.itens.count(), 1)

    def test_telefone_guarda_so_digitos_e_exige_dez(self):
        aplicar_estado(self.pedido, {'telefone': '(64) 99236-6181'})
        self.assertEqual(self.pedido.telefone, '64992366181')
        self.assertNotIn('telefone', faltando(self.pedido))

        aplicar_estado(self.pedido, {'telefone': '12345'})
        self.assertEqual(self.pedido.telefone, '12345')
        self.assertIn('telefone', faltando(self.pedido))

    def test_campo_vazio_ou_invalido_nao_apaga_valor_anterior(self):
        aplicar_estado(self.pedido, {'nome_cliente': 'Ana', 'tipo': 'entrega'})

        aplicar_estado(self.pedido, {'nome_cliente': '', 'tipo': 'voando'})

        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.nome_cliente, 'Ana')
        self.assertEqual(self.pedido.tipo, 'entrega')

    def test_ignora_campo_que_o_cliente_nao_disse(self):
        # Caso real: o cliente só disse o nome e o modelo inventou o resto.
        falas = 'quero 2 jantinhas, meu nome é Ana'

        aplicar_estado(self.pedido, {
            'nome_cliente': 'Ana', 'telefone': '(null)', 'tipo': 'entrega',
            'endereco': '(', 'pagamento': 'dinheiro', 'observacao': ' ',
        }, falas)

        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.nome_cliente, 'Ana')  # o cliente disse
        self.assertEqual(
            (self.pedido.telefone, self.pedido.tipo, self.pedido.endereco, self.pedido.pagamento),
            ('', '', '', ''),
        )

    def test_ignora_dado_inventado_mesmo_com_formato_valido(self):
        falas = 'oi, quero um espeto'

        aplicar_estado(self.pedido, {
            'nome_cliente': 'João', 'telefone': '64 99999-1111', 'endereco': 'Rua das Flores 123',
            'observacao': 'sem cebola',
        }, falas)

        self.pedido.refresh_from_db()
        self.assertEqual(
            (self.pedido.nome_cliente, self.pedido.telefone, self.pedido.endereco, self.pedido.observacao),
            ('', '', '', ''),
        )

    def test_aceita_o_que_o_cliente_disse_mesmo_com_acento_e_maiuscula(self):
        falas = ('meu nome é ana silva, quero para ENTREGA na Rua das Flores 123, centro. '
                 'Pago no cartão. Meu telefone é 64 99236-6181. Sem cebola, por favor')

        aplicar_estado(self.pedido, {
            'nome_cliente': 'Ana Silva', 'telefone': '(64) 99236-6181', 'tipo': 'entrega',
            'endereco': 'Rua das Flores 123, Centro', 'pagamento': 'cartao', 'observacao': 'Sem cebola',
        }, falas)

        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.nome_cliente, 'Ana Silva')
        self.assertEqual(self.pedido.telefone, '64992366181')
        self.assertEqual(self.pedido.tipo, 'entrega')
        self.assertEqual(self.pedido.endereco, 'Rua das Flores 123, Centro')
        self.assertEqual(self.pedido.pagamento, 'cartao')
        self.assertEqual(self.pedido.observacao, 'Sem cebola')

    def test_valor_ja_guardado_nao_e_apagado_quando_sai_da_janela_de_falas(self):
        aplicar_estado(self.pedido, {'nome_cliente': 'Ana'}, 'meu nome é Ana')

        aplicar_estado(self.pedido, {'nome_cliente': 'Ana', 'tipo': 'retirada'}, 'quero retirar')

        self.pedido.refresh_from_db()
        self.assertEqual((self.pedido.nome_cliente, self.pedido.tipo), ('Ana', 'retirada'))

    def cardapio_real(self):
        """O cardápio de verdade do Ponto Frio (ids na ordem de criação)."""
        nomes = [
            ('Espeto de frango', 'comida'), ('Espeto de carne', 'comida'),
            ('Espeto de Almondega', 'comida'), ('Coca-Cola', 'bebida'),
            ('Pepsi Black', 'bebida'), ('Pepsi', 'bebida'),
        ]
        return {
            nome: Produto.objects.create(nome=nome, categoria=cat, preco=Decimal('8.00'))
            for nome, cat in nomes
        }

    def nomes_dos_itens(self):
        return sorted(i.nome for i in self.pedido.itens.all())

    def test_descarta_item_que_o_cliente_nao_pediu(self):
        # Caso real: o cliente pediu só 2 espetos de carne e o modelo acrescentou mais itens.
        p = self.cardapio_real()
        falas = 'quero 2 espetos de carne, meu nome é Ana'

        aplicar_estado(self.pedido, {'itens': [
            item(p['Espeto de carne'], 2), item(p['Espeto de Almondega'], 1),
            item(p['Coca-Cola'], 2), item(p['Pepsi Black'], 2),
        ]}, falas)

        self.assertEqual(self.nomes_dos_itens(), ['Espeto de carne'])
        self.assertEqual(resumo(self.pedido)['total'], 'R$ 16,00')

    def test_palavra_comum_a_varios_produtos_sozinha_nao_basta(self):
        p = self.cardapio_real()

        # "espetos" é palavra de 3 produtos: o cliente ainda não disse qual.
        aplicar_estado(self.pedido, {'itens': [item(p['Espeto de frango'], 2)]}, 'quero 2 espetos')

        self.assertEqual(self.nomes_dos_itens(), [])

    def test_aceita_plural_acento_e_nome_parcial(self):
        p = self.cardapio_real()
        falas = 'me vê 3 de ALMÔNDEGAS e uma coca'

        aplicar_estado(self.pedido, {'itens': [
            item(p['Espeto de Almondega'], 3), item(p['Coca-Cola'], 1),
        ]}, falas)

        self.assertEqual(self.nomes_dos_itens(), ['Coca-Cola', 'Espeto de Almondega'])

    def test_pepsi_nao_vira_pepsi_black(self):
        p = self.cardapio_real()
        falas = 'uma pepsi'

        aplicar_estado(self.pedido, {'itens': [item(p['Pepsi'], 1), item(p['Pepsi Black'], 1)]}, falas)

        self.assertEqual(self.nomes_dos_itens(), ['Pepsi'])

    def test_cliente_pode_remover_item_que_ja_tinha_pedido(self):
        p = self.cardapio_real()
        falas = 'quero uma coca e 2 espetos de carne'
        aplicar_estado(self.pedido, {'itens': [item(p['Coca-Cola']), item(p['Espeto de carne'], 2)]}, falas)

        # Depois o cliente diz "tira a coca": o modelo manda a lista sem ela.
        aplicar_estado(self.pedido, {'itens': [item(p['Espeto de carne'], 2)]}, falas + '\ntira a coca')

        self.assertEqual(self.nomes_dos_itens(), ['Espeto de carne'])

    def test_item_pelo_nome_do_produto(self):
        # O modelo pequeno acerta mais copiando o NOME do cardápio do que adivinhando o id.
        p = self.cardapio_real()

        aplicar_estado(self.pedido, {'itens': [
            {'produto': 'Espeto de carne', 'quantidade': 2},
            {'produto': 'coca-cola', 'quantidade': '1'},
            {'produto': 'pepsi', 'quantidade': 1},
            {'produto': 'Pepsi Black', 'quantidade': 1},
        ]}, 'quero 2 espetos de carne, uma coca-cola, uma pepsi e uma pepsi black')

        self.assertEqual(self.nomes_dos_itens(), ['Coca-Cola', 'Espeto de carne', 'Pepsi', 'Pepsi Black'])

    def test_nome_ambiguo_ou_desconhecido_e_descartado(self):
        self.cardapio_real()

        aplicar_estado(self.pedido, {'itens': [
            {'produto': 'espeto', 'quantidade': 2},       # qual dos 3?
            {'produto': 'pizza', 'quantidade': 1},        # não existe
            {'produto': '', 'quantidade': 1},
            {'produto': 42, 'quantidade': 1},
        ]})

        self.assertEqual(self.nomes_dos_itens(), [])

    def test_item_pelo_nome_tambem_passa_pela_trava_das_falas(self):
        self.cardapio_real()

        aplicar_estado(self.pedido, {'itens': [
            {'produto': 'Espeto de carne', 'quantidade': 2},
            {'produto': 'Coca-Cola', 'quantidade': 2},  # o cliente não pediu
        ]}, 'quero 2 espetos de carne')

        self.assertEqual(self.nomes_dos_itens(), ['Espeto de carne'])

    def test_instrucao_conversa_resume_o_que_foi_anotado_sem_lista_nem_id(self):
        produto = criar_produto('Jantinha')
        self.assertNotIn('Já anotado', instrucao_conversa(self.pedido))  # nada anotado ainda

        aplicar_estado(self.pedido, {'itens': [item(produto, 2)]})
        texto = instrucao_conversa(self.pedido)

        self.assertIn('Já anotado: 2 Jantinha.', texto)
        self.assertNotIn('produto_id', texto)
        self.assertNotIn('R$', texto)  # o preço aparece só no resumo da tela

    def test_instrucao_conversa_segue_a_ordem_do_que_falta(self):
        produto = criar_produto()
        self.assertIn('o que o cliente quer pedir', instrucao_conversa(self.pedido))

        aplicar_estado(self.pedido, {'itens': [item(produto)]})
        self.assertIn('nome', instrucao_conversa(self.pedido))

        aplicar_estado(self.pedido, {'nome_cliente': 'Ana', 'telefone': '64992366181'})
        self.assertIn('entrega ou retirada', instrucao_conversa(self.pedido))

        aplicar_estado(self.pedido, {'tipo': 'entrega'})
        self.assertIn('endereço', instrucao_conversa(self.pedido))

        aplicar_estado(self.pedido, {'endereco': 'Rua das Flores 123'})
        self.assertIn('forma de pagamento', instrucao_conversa(self.pedido))

        aplicar_estado(self.pedido, {'pagamento': 'pix'})
        self.assertIn('Confirmar pedido', instrucao_conversa(self.pedido))

    def test_faltando_entrega_exige_endereco_e_retirada_nao(self):
        produto = criar_produto()
        completar(self.pedido, produto)
        aplicar_estado(self.pedido, {'tipo': 'entrega'})

        self.assertEqual(faltando(self.pedido), ['endereço'])
        self.assertFalse(resumo(self.pedido)['completo'])

        aplicar_estado(self.pedido, {'tipo': 'retirada'})

        self.assertEqual(faltando(self.pedido), [])
        self.assertTrue(resumo(self.pedido)['completo'])

    def test_confirmar_vira_novo_e_grava_hora(self):
        completar(self.pedido, criar_produto())
        copia_antiga = Pedido.objects.get(pk=self.pedido.pk)  # ainda "rascunho" na memória

        confirmar(self.pedido)

        self.assertEqual(self.pedido.status, Pedido.Status.NOVO)
        self.assertIsNotNone(self.pedido.confirmado_em)
        # Segunda tentativa, com uma cópia desatualizada: o banco não deixa confirmar de novo.
        with self.assertRaises(PedidoIncompleto) as erro:
            confirmar(copia_antiga)
        self.assertEqual(erro.exception.faltando, ['pedido já confirmado'])
        self.assertEqual(Pedido.objects.filter(status=Pedido.Status.NOVO).count(), 1)

    def test_confirmar_incompleto_lista_o_que_falta(self):
        with self.assertRaises(PedidoIncompleto) as erro:
            confirmar(self.pedido)

        self.assertEqual(erro.exception.faltando, faltando(self.pedido))
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.status, Pedido.Status.RASCUNHO)

    def test_confirmar_rejeita_item_de_produto_indisponivel(self):
        produto = criar_produto('Jantinha')
        completar(self.pedido, produto)

        produto.disponivel = False
        produto.save()
        with self.assertRaises(PedidoIncompleto) as erro:
            confirmar(self.pedido)
        self.assertEqual(erro.exception.faltando, ['item indisponível: Jantinha'])

        produto.delete()  # apagado de vez: o item fica sem produto
        with self.assertRaises(PedidoIncompleto):
            confirmar(self.pedido)
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.status, Pedido.Status.RASCUNHO)

    def test_confirmar_mantem_o_preco_que_o_cliente_viu(self):
        produto = criar_produto(preco='10.00')
        completar(self.pedido, produto)
        total_visto = resumo(self.pedido)['total']

        produto.preco = Decimal('12.00')  # o dono mexe no preço depois do resumo
        produto.save()
        confirmar(self.pedido)

        self.assertEqual(self.pedido.itens.get().preco_unitario, Decimal('10.00'))
        self.assertEqual(resumo(self.pedido)['total'], total_visto)

    def test_obter_rascunho_reusa_e_cria_novo_apos_confirmar(self):
        self.assertEqual(obter_rascunho(self.conversa), self.pedido)  # reaproveita

        completar(self.pedido, criar_produto())
        confirmar(self.pedido)
        novo = obter_rascunho(self.conversa)

        self.assertNotEqual(novo.pk, self.pedido.pk)
        self.assertEqual(novo.status, Pedido.Status.RASCUNHO)
        self.assertEqual(self.conversa.pedidos.count(), 2)

    def test_descrever_rascunho(self):
        self.assertEqual(descrever_rascunho(self.pedido), 'PEDIDO ATUAL: vazio.')

        produto = criar_produto('Jantinha')
        aplicar_estado(self.pedido, {'itens': [item(produto, 2)], 'nome_cliente': 'Ana'})
        texto = descrever_rascunho(self.pedido)

        self.assertTrue(texto.startswith('PEDIDO ATUAL:'))
        self.assertIn('2x Jantinha', texto)
        self.assertNotIn('produto_id', texto)  # id interno não pode vazar para a conversa
        self.assertIn('Ana', texto)


class CardapioTests(TestCase):
    def test_cardapio_nao_mostra_id_por_padrao(self):
        produto = criar_produto('Jantinha', '12.50')

        self.assertIn('- Jantinha: R$ 12,50', montar_cardapio())
        self.assertNotIn(f'[{produto.pk}]', montar_cardapio())

    def test_cardapio_pode_mostrar_o_id(self):
        produto = criar_produto('Jantinha', '12.50')

        self.assertIn(f'- [{produto.pk}] Jantinha: R$ 12,50', montar_cardapio(com_ids=True))


class ChatPedidoTests(SimulaOllama, TestCase):
    def setUp(self):
        self.conversa = Conversa.objects.create()
        self.url_enviar = reverse('chatbot:enviar_mensagem', args=[self.conversa.pk])
        self.url_confirmar = reverse('chatbot:confirmar_pedido', args=[self.conversa.pk])
        self.jantinha = criar_produto('Jantinha', '12.50')

    def rascunho(self):
        return self.conversa.pedidos.get(status=Pedido.Status.RASCUNHO)

    def pedir_jantinhas(self, quantidade=2):
        """Uma conversa em que o cliente pediu jantinhas e deu todos os dados (retirada, pix)."""
        self.simular_ollama(extracao={
            'itens': [{'produto': 'Jantinha', 'quantidade': quantidade}], 'nome_cliente': 'Ana',
            'telefone': '64992366181', 'tipo': 'retirada', 'pagamento': 'pix',
        })
        self.client.post(self.url_enviar, {
            'mensagem': 'quero 2 jantinhas, sou a Ana, 64 99236-6181, vou retirar e pago no pix',
        })

    def test_enviar_aplica_a_extracao_ao_rascunho(self):
        self.simular_ollama(extracao={'itens': [{'produto': 'Jantinha', 'quantidade': 2}]})

        resposta = self.client.post(self.url_enviar, {'mensagem': 'quero 2 jantinhas'})

        self.assertEqual(self.rascunho().itens.get().quantidade, 2)
        pedido = resposta.json()['pedido']
        self.assertEqual(pedido['total'], 'R$ 25,00')
        self.assertFalse(pedido['completo'])

    def test_total_vem_do_codigo_nao_do_modelo(self):
        self.simular_ollama(extracao={'itens': [{'produto': 'Jantinha', 'quantidade': 2}], 'total': 'R$ 1,00'})

        resposta = self.client.post(self.url_enviar, {'mensagem': 'quero 2 jantinhas'})

        self.assertEqual(resposta.json()['pedido']['total'], 'R$ 25,00')

    def test_item_que_o_cliente_nao_pediu_nao_entra(self):
        criar_produto('Refri', '5.00')
        self.simular_ollama(extracao={'itens': [
            {'produto': 'Jantinha', 'quantidade': 2}, {'produto': 'Refri', 'quantidade': 3},
        ]})

        self.client.post(self.url_enviar, {'mensagem': 'quero 2 jantinhas'})

        self.assertEqual([i.nome for i in self.rascunho().itens.all()], ['Jantinha'])

    def test_falas_anteriores_do_cliente_valem_como_evidencia(self):
        self.simular_ollama()
        self.client.post(self.url_enviar, {'mensagem': 'meu nome é Ana'})
        self.simular_ollama(extracao={'itens': [{'produto': 'Jantinha', 'quantidade': 1}], 'nome_cliente': 'Ana'})

        self.client.post(self.url_enviar, {'mensagem': 'quero uma jantinha'})

        self.assertEqual(self.rascunho().nome_cliente, 'Ana')

    def test_erro_na_extracao_nao_altera_o_rascunho_nem_salva_mensagens(self):
        self.simular_ollama(extracao={'itens': [{'produto': 'Jantinha', 'quantidade': 1}]})
        self.client.post(self.url_enviar, {'mensagem': 'quero uma jantinha'})
        self.simular_ollama(erro_extracao=OllamaError('fora do ar'))

        resposta = self.client.post(self.url_enviar, {'mensagem': 'mais uma jantinha'})

        self.assertEqual(resposta.status_code, 503)
        self.assertEqual(self.rascunho().itens.get().quantidade, 1)
        self.assertEqual(self.conversa.mensagens.count(), 2)  # só as da 1ª mensagem

    def test_enviar_manda_o_rascunho_atual_para_a_extracao(self):
        self.simular_ollama(extracao={'itens': [{'produto': 'Jantinha', 'quantidade': 2}]})
        self.client.post(self.url_enviar, {'mensagem': 'quero 2 jantinhas'})
        extrair, _ = self.simular_ollama()

        self.client.post(self.url_enviar, {'mensagem': 'só isso'})

        self.assertIn('2x Jantinha', extrair.call_args.args[1])

    def test_resposta_mostra_o_anotado_e_a_proxima_pergunta(self):
        self.simular_ollama(extracao={'itens': [{'produto': 'Jantinha', 'quantidade': 2}]})

        resposta = self.client.post(self.url_enviar, {'mensagem': 'quero 2 jantinhas'})

        texto = resposta.json()['resposta']
        self.assertIn('Já anotado: 2 Jantinha', texto)
        self.assertIn('Qual seu nome?', texto)

    def test_confirmar_pedido_completo(self):
        self.pedir_jantinhas()
        rascunho = self.rascunho()

        resposta = self.client.post(self.url_confirmar)

        self.assertEqual(resposta.status_code, 200)
        corpo = resposta.json()
        self.assertEqual(corpo['numero'], rascunho.pk)
        self.assertEqual(corpo['total'], 'R$ 25,00')
        rascunho.refresh_from_db()
        self.assertEqual(rascunho.status, Pedido.Status.NOVO)
        ultima = self.conversa.mensagens.last()
        self.assertEqual(ultima.papel, 'assistant')
        self.assertIn(f'#{rascunho.pk}', ultima.conteudo)

    def test_confirmar_nao_chama_o_ollama(self):
        self.pedir_jantinhas()
        extrair, falar = self.simular_ollama()

        self.client.post(self.url_confirmar)

        extrair.assert_not_called()
        falar.assert_not_called()

    def test_confirmar_incompleto_responde_400(self):
        self.simular_ollama(extracao={'itens': [{'produto': 'Jantinha', 'quantidade': 1}]})
        self.client.post(self.url_enviar, {'mensagem': 'quero uma jantinha'})

        resposta = self.client.post(self.url_confirmar)

        self.assertEqual(resposta.status_code, 400)
        self.assertTrue(resposta.json()['erro'].startswith('Seu pedido ainda não está completo'))
        self.assertEqual(self.rascunho().status, Pedido.Status.RASCUNHO)

    def test_confirmar_duas_vezes_gera_um_so_pedido_novo(self):
        self.pedir_jantinhas()

        primeira = self.client.post(self.url_confirmar)
        segunda = self.client.post(self.url_confirmar)

        self.assertEqual(primeira.status_code, 200)
        self.assertEqual(segunda.status_code, 400)
        self.assertEqual(Pedido.objects.filter(status=Pedido.Status.NOVO).count(), 1)

    def test_depois_de_confirmar_o_cliente_comeca_um_pedido_novo(self):
        self.pedir_jantinhas()
        self.client.post(self.url_confirmar)
        self.simular_ollama(extracao={'itens': [{'produto': 'Jantinha', 'quantidade': 1}]})

        self.client.post(self.url_enviar, {'mensagem': 'quero mais uma jantinha'})

        self.assertEqual(self.conversa.pedidos.count(), 2)
        self.assertEqual(self.rascunho().itens.get().quantidade, 1)

    def test_confirmar_exige_post(self):
        self.assertEqual(self.client.get(self.url_confirmar).status_code, 405)


class ChatPaginaPedidoTests(TestCase):
    """A página do chat embute o resumo do rascunho e sabe para onde enviar a confirmação."""

    def setUp(self):
        self.conversa = Conversa.objects.create()
        self.url = reverse('chatbot:conversa', args=[self.conversa.pk])

    def rascunho_com_item(self, nome='Jantinha'):
        rascunho = Pedido.objects.create(conversa=self.conversa)
        ItemPedido.objects.create(pedido=rascunho, nome=nome, preco_unitario=Decimal('12.50'), quantidade=2)
        return rascunho

    def test_pagina_embute_resumo_do_rascunho(self):
        self.rascunho_com_item()

        resposta = self.client.get(self.url)

        self.assertContains(resposta, 'id="dados-pedido"')
        self.assertContains(resposta, 'Jantinha')
        self.assertContains(resposta, 'R$ 25,00')

    def test_nomes_com_html_vao_escapados_na_pagina(self):
        self.rascunho_com_item(nome='<b>X</b>')

        resposta = self.client.get(self.url)

        self.assertNotContains(resposta, '<b>X</b>')  # json_script escapa o "<" como <

    def test_pagina_aponta_para_a_url_de_confirmacao(self):
        resposta = self.client.get(self.url)

        self.assertContains(resposta, reverse('chatbot:confirmar_pedido', args=[self.conversa.pk]))

    def test_abrir_a_pagina_nao_cria_pedido(self):
        self.client.get(self.url)

        self.assertEqual(self.conversa.pedidos.count(), 0)
