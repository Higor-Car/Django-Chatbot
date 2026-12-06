import json
import urllib.error
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Conversa, Mensagem
from .apoio_testes import SimulaOllama
from .ollama import ESQUEMA_EXTRACAO, OllamaError, extrair_pedido, gerar_fala
from .pedido import instrucao_conversa


class RespostaFalsa:
    """Imita o objeto devolvido por urllib.request.urlopen."""

    def __init__(self, dados):
        self._corpo = json.dumps(dados).encode('utf-8')

    def read(self):
        return self._corpo

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def resposta_da_extracao(**campos):
    """Resposta falsa do Ollama para a extração: o JSON vem como TEXTO dentro de message.content."""
    dados = {'itens': [], 'nome_cliente': '', 'telefone': '', 'tipo': '', 'endereco': '',
             'pagamento': '', 'observacao': ''}
    dados.update(campos)
    return RespostaFalsa({'message': {'role': 'assistant', 'content': json.dumps(dados)}})


def resposta_em_texto(texto):
    return RespostaFalsa({'message': {'role': 'assistant', 'content': texto}})


@override_settings(
    OLLAMA_URL='http://ollama.teste', OLLAMA_MODEL='modelo-teste',
    CHATBOT_SYSTEM_PROMPT='Seja breve.', CHATBOT_EXTRACAO_PROMPT='Extraia o pedido.',
)
class ClienteOllamaTests(TestCase):
    @mock.patch('chatbot.ollama.urllib.request.urlopen')
    def test_extrair_envia_esquema_prompt_e_historico(self, urlopen):
        urlopen.return_value = resposta_da_extracao(nome_cliente='Ana')

        dados = extrair_pedido([{'role': 'user', 'content': 'Oi'}])

        self.assertEqual(dados, {
            'itens': [], 'nome_cliente': 'Ana', 'telefone': '', 'tipo': '',
            'endereco': '', 'pagamento': '', 'observacao': '',
        })
        requisicao = urlopen.call_args.args[0]
        self.assertEqual(requisicao.full_url, 'http://ollama.teste/api/chat')
        enviado = json.loads(requisicao.data)
        self.assertEqual(enviado['model'], 'modelo-teste')
        self.assertFalse(enviado['stream'])
        self.assertEqual(enviado['format'], ESQUEMA_EXTRACAO)
        self.assertEqual(enviado['options'], {'temperature': 0})  # extrair dados pede resposta estável
        self.assertEqual(enviado['messages'], [
            {'role': 'system', 'content': 'Extraia o pedido.\n\nNenhum item está disponível no momento.'},
            {'role': 'user', 'content': 'Oi'},
        ])

    @mock.patch('chatbot.ollama.urllib.request.urlopen')
    def test_extrair_manda_o_rascunho_no_system_prompt(self, urlopen):
        urlopen.return_value = resposta_da_extracao()

        extrair_pedido([{'role': 'user', 'content': 'Oi'}], 'PEDIDO ATUAL: vazio.')

        sistema = json.loads(urlopen.call_args.args[0].data)['messages'][0]['content']
        self.assertTrue(sistema.endswith('\n\nPEDIDO ATUAL: vazio.'))

    @mock.patch('chatbot.ollama.urllib.request.urlopen')
    def test_extrair_itens_e_campos_chegam_ao_codigo(self, urlopen):
        urlopen.return_value = resposta_da_extracao(
            itens=[{'produto': 'Espeto de carne', 'quantidade': 2}], tipo='retirada',
        )

        dados = extrair_pedido([{'role': 'user', 'content': 'Oi'}])

        self.assertEqual(dados['itens'], [{'produto': 'Espeto de carne', 'quantidade': 2}])
        self.assertEqual(dados['tipo'], 'retirada')

    @mock.patch('chatbot.ollama.urllib.request.urlopen')
    def test_extrair_chaves_ausentes_ou_de_tipo_errado_viram_padrao(self, urlopen):
        urlopen.return_value = RespostaFalsa({'message': {'content': json.dumps(
            {'itens': 'nenhum', 'telefone': 123},
        )}})

        dados = extrair_pedido([{'role': 'user', 'content': 'Oi'}])

        self.assertEqual(dados['itens'], [])
        self.assertEqual(dados['telefone'], '')
        self.assertEqual(dados['nome_cliente'], '')

    @mock.patch('chatbot.ollama.urllib.request.urlopen')
    def test_extrair_json_invalido_tenta_de_novo_uma_vez(self, urlopen):
        urlopen.side_effect = [resposta_em_texto('isso não é json'), resposta_da_extracao(nome_cliente='Ana')]

        dados = extrair_pedido([{'role': 'user', 'content': 'Oi'}])

        self.assertEqual(urlopen.call_count, 2)
        self.assertEqual(dados['nome_cliente'], 'Ana')

    @mock.patch('chatbot.ollama.urllib.request.urlopen')
    def test_extrair_json_invalido_duas_vezes_vira_erro_amigavel(self, urlopen):
        urlopen.side_effect = [resposta_em_texto('quebrado'), resposta_em_texto('[1, 2]')]  # 2º nem é objeto

        with self.assertRaisesMessage(OllamaError, 'resposta inválida'):
            extrair_pedido([{'role': 'user', 'content': 'Oi'}])
        self.assertEqual(urlopen.call_count, 2)

    @mock.patch('chatbot.ollama.urllib.request.urlopen')
    def test_gerar_fala_sem_formato_e_com_proximo_passo(self, urlopen):
        urlopen.return_value = resposta_em_texto('  Qual o seu telefone?  ')

        fala = gerar_fala([{'role': 'user', 'content': 'Oi'}], 'PEDIDO ATUAL: vazio.', 'Pergunte o telefone.')

        self.assertEqual(fala, 'Qual o seu telefone?')
        enviado = json.loads(urlopen.call_args.args[0].data)
        self.assertNotIn('format', enviado)  # a fala é texto livre
        self.assertEqual(enviado['messages'][0]['content'], (
            'Seja breve.\n\nNenhum item está disponível no momento.'
            '\n\nPEDIDO ATUAL: vazio.\n\nPRÓXIMO PASSO: Pergunte o telefone.'
        ))

    @mock.patch('chatbot.ollama.urllib.request.urlopen')
    def test_gerar_fala_vazia_vira_erro(self, urlopen):
        urlopen.return_value = resposta_em_texto('   ')

        with self.assertRaisesMessage(OllamaError, 'resposta vazia'):
            gerar_fala([{'role': 'user', 'content': 'Oi'}])

    @mock.patch('chatbot.ollama.urllib.request.urlopen')
    def test_gerar_fala_tira_o_rotulo_interno_que_o_modelo_copiou(self, urlopen):
        urlopen.return_value = resposta_em_texto('Conseguiu, Ana. PRÓXIMO PASSO: Qual o seu telefone?')

        fala = gerar_fala([{'role': 'user', 'content': 'Oi'}], proximo_passo='Pergunte o telefone.')

        self.assertEqual(fala, 'Conseguiu, Ana. Qual o seu telefone?')

    @mock.patch('chatbot.ollama.urllib.request.urlopen', side_effect=urllib.error.URLError('recusado'))
    def test_ollama_desligado_vira_erro_amigavel(self, _):
        with self.assertRaisesMessage(OllamaError, 'Não consegui falar com o Ollama'):
            extrair_pedido([{'role': 'user', 'content': 'Oi'}])

    @mock.patch('chatbot.ollama.urllib.request.urlopen')
    def test_modelo_nao_baixado_sugere_pull(self, urlopen):
        urlopen.side_effect = urllib.error.HTTPError('url', 404, 'Not Found', {}, None)
        with self.assertRaisesMessage(OllamaError, 'ollama pull modelo-teste'):
            gerar_fala([{'role': 'user', 'content': 'Oi'}])


class ChatViewsTests(SimulaOllama, TestCase):
    def setUp(self):
        self.conversa = Conversa.objects.create()
        self.url_enviar = reverse('chatbot:enviar_mensagem', args=[self.conversa.pk])

    def test_pagina_inicial_e_da_conversa_carregam(self):
        self.assertEqual(self.client.get(reverse('chatbot:inicio')).status_code, 200)
        resposta = self.client.get(reverse('chatbot:conversa', args=[self.conversa.pk]))
        self.assertContains(resposta, 'Nova conversa')

    def test_nova_conversa_redireciona_para_ela(self):
        resposta = self.client.post(reverse('chatbot:nova_conversa'))
        nova = Conversa.objects.exclude(pk=self.conversa.pk).get()
        self.assertRedirects(resposta, reverse('chatbot:conversa', args=[nova.pk]))

    def test_enviar_salva_mensagens_e_define_titulo(self):
        extrair, falar = self.simular_ollama(fala='Tudo ótimo!')

        resposta = self.client.post(self.url_enviar, {'mensagem': '  Como você está?  '})

        self.assertEqual(resposta.status_code, 200)
        corpo = resposta.json()
        self.assertEqual((corpo['resposta'], corpo['titulo']), ('Tudo ótimo!', 'Como você está?'))
        self.assertIn('pedido', corpo)
        historico = [{'role': 'user', 'content': 'Como você está?'}]
        extrair.assert_called_once_with(historico, 'PEDIDO ATUAL: vazio.')
        falar.assert_called_once_with(
            historico, proximo_passo=instrucao_conversa(self.conversa.pedidos.get()),
        )
        self.assertEqual(
            list(self.conversa.mensagens.values_list('papel', 'conteudo')),
            [('user', 'Como você está?'), ('assistant', 'Tudo ótimo!')],
        )

    def test_envia_historico_anterior_como_contexto(self):
        extrair, falar = self.simular_ollama(fala='Resposta 2')
        Mensagem.objects.create(conversa=self.conversa, papel='user', conteudo='Meu nome é Ana')
        Mensagem.objects.create(conversa=self.conversa, papel='assistant', conteudo='Oi, Ana!')
        self.conversa.titulo = 'Apresentação'
        self.conversa.save()

        self.client.post(self.url_enviar, {'mensagem': 'Qual é meu nome?'})

        esperado = [
            {'role': 'user', 'content': 'Meu nome é Ana'},
            {'role': 'assistant', 'content': 'Oi, Ana!'},
            {'role': 'user', 'content': 'Qual é meu nome?'},
        ]
        self.assertEqual(extrair.call_args.args[0], esperado)
        self.assertEqual(falar.call_args.args[0], esperado)
        self.conversa.refresh_from_db()
        self.assertEqual(self.conversa.titulo, 'Apresentação')  # título só muda na 1ª mensagem

    @override_settings(CHATBOT_HISTORY_LIMIT=2)
    def test_historico_respeita_limite(self):
        extrair, _ = self.simular_ollama()
        for i in range(5):
            Mensagem.objects.create(conversa=self.conversa, papel='user', conteudo=f'm{i}')

        self.client.post(self.url_enviar, {'mensagem': 'nova'})

        enviados = [m['content'] for m in extrair.call_args.args[0]]
        self.assertEqual(enviados, ['m3', 'm4', 'nova'])

    def test_erro_do_ollama_nao_salva_nada(self):
        self.simular_ollama(erro_extracao=OllamaError('Ollama fora do ar'))

        resposta = self.client.post(self.url_enviar, {'mensagem': 'Oi'})

        self.assertEqual(resposta.status_code, 503)
        self.assertEqual(resposta.json(), {'erro': 'Ollama fora do ar'})
        self.assertFalse(Mensagem.objects.exists())

    def test_mensagem_vazia_ou_longa_e_rejeitada(self):
        extrair, _ = self.simular_ollama()
        self.assertEqual(self.client.post(self.url_enviar, {'mensagem': '   '}).status_code, 400)
        self.assertEqual(self.client.post(self.url_enviar, {'mensagem': 'x' * 4001}).status_code, 400)
        extrair.assert_not_called()

    def test_enviar_exige_post(self):
        self.assertEqual(self.client.get(self.url_enviar).status_code, 405)

    def test_excluir_conversa(self):
        resposta = self.client.post(reverse('chatbot:excluir_conversa', args=[self.conversa.pk]))
        self.assertRedirects(resposta, reverse('chatbot:inicio'))
        self.assertFalse(Conversa.objects.exists())

    def test_excluir_conversa_via_menu_responde_json(self):
        outra = Conversa.objects.create(titulo='Fica')
        resposta = self.client.post(
            reverse('chatbot:excluir_conversa', args=[self.conversa.pk]),
            headers={'Accept': 'application/json'},
        )
        self.assertEqual(resposta.json(), {'ok': True})
        self.assertEqual(list(Conversa.objects.all()), [outra])

    def test_renomear_conversa(self):
        url = reverse('chatbot:renomear_conversa', args=[self.conversa.pk])
        resposta = self.client.post(url, {'titulo': '  Receitas de bolo  '})
        self.assertEqual(resposta.json(), {'titulo': 'Receitas de bolo'})
        self.conversa.refresh_from_db()
        self.assertEqual(self.conversa.titulo, 'Receitas de bolo')

    def test_renomear_nao_muda_ordem_da_lista(self):
        mais_recente = Conversa.objects.create(titulo='Mais recente')
        self.client.post(reverse('chatbot:renomear_conversa', args=[self.conversa.pk]), {'titulo': 'Novo nome'})
        self.assertEqual(Conversa.objects.first(), mais_recente)

    def test_renomear_rejeita_nome_vazio(self):
        url = reverse('chatbot:renomear_conversa', args=[self.conversa.pk])
        self.assertEqual(self.client.post(url, {'titulo': '   '}).status_code, 400)
        self.conversa.refresh_from_db()
        self.assertEqual(self.conversa.titulo, 'Nova conversa')

    def test_pagina_carrega_renderizador_de_markdown(self):
        from django.contrib.staticfiles import finders

        resposta = self.client.get(reverse('chatbot:conversa', args=[self.conversa.pk]))
        self.assertContains(resposta, 'chatbot/markdown.js')
        self.assertIsNotNone(finders.find('chatbot/markdown.js'))

    def test_resposta_do_modelo_vai_escapada_no_html(self):
        # O Markdown é formatado no navegador; o servidor nunca deve mandar HTML do modelo sem escapar.
        Mensagem.objects.create(conversa=self.conversa, papel='assistant', conteudo='<script>alert(1)</script>')
        resposta = self.client.get(reverse('chatbot:conversa', args=[self.conversa.pk]))
        self.assertContains(resposta, '&lt;script&gt;alert(1)&lt;/script&gt;')
        self.assertNotContains(resposta, '<script>alert(1)</script>')

    def test_pagina_mostra_menu_de_opcoes(self):
        resposta = self.client.get(reverse('chatbot:conversa', args=[self.conversa.pk]))
        self.assertContains(resposta, 'aria-haspopup="menu"')
        self.assertContains(resposta, reverse('chatbot:renomear_conversa', args=[self.conversa.pk]))
