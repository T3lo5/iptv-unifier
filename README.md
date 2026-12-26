# IPTV Unifier

Consolidador Python de índices M3U de canais gratuitos e autorizados. Não hospeda áudio, vídeo ou proxy. Sem dependências externas. Python 3.10+.

## Fontes

- [IPTV-ORG](https://github.com/iptv-org/iptv): índice mundial.
- [Free-TV](https://github.com/Free-TV/IPTV): lista mundial.
- [Free-Codecs](https://www.free-codecs.com/app/iptv-finder/playlist/): categorias; deriva do IPTV-ORG. Os seis URLs fornecidos estão cadastrados; outras dez categorias conhecidas e novos links de categoria detectados no catálogo são testados como candidatos. Um HTTP bem-sucedido não é suficiente: o conteúdo deve ser um índice M3U válido.
- As listas por país do Free-Codecs já derivam do índice mundial; nesta versão não se tenta adivinhar seus caminhos de arquivo. Links diretos M3U encontrados no catálogo são considerados.

## Executar

```sh
python3 -m unittest discover -s tests -v
python3 merge.py --review .review
```

O relatório `public/report.json` mostra entradas, falhas de fonte, duplicados, canais aprovados e aprovações ausentes. `.review/candidates.json` contém URLs e hashes para revisão local; nunca faça commit ou publique esse arquivo. Não abre os vídeos. M3U bem-formado não prova reprodução nem autorização.

### Confiança por fonte

O operador optou por revisão das **fontes** em vez de auditoria individual de milhares de URLs. `approvals.json` registra IPTV-ORG, Free-TV e Free-Codecs como fontes confiáveis, com links para os critérios de curadoria documentados. Isso não certifica a licença ou reprodução de cada stream: o projeto só publica links e metadados, sem hospedar nem retransmitir vídeo.

URLs de streaming são preservadas sem remover parâmetros normais de distribuição, inclusive token, assinatura e expiração fornecidos pela fonte. Permanecem excluídas URLs com indícios explícitos de credenciais privadas de conta (usuário/senha na URL, senha, chave de API, token de acesso de conta ou sessão). Isso não garante que tokens de distribuição continuem válidos nem que os canais reproduzam. O campo `blocked` aceita o SHA-256 da URL exata para exclusão de qualquer fonte. `approved` permite aprovações individuais adicionais, com evidência. Não adicione fontes desconhecidas sem revisar a política delas. Se uma fonte inicial confiável falhar, o deploy é bloqueado para evitar substituir a playlist completa por uma parcial. Falhas em categorias descobertas extras são reportadas e não bloqueiam.

## Deduplicação

Agrupa URL exata ou tvg-id, ou nome normalizado + tvg-country quando não existe ID. Sem esses sinais mantém homônimos distintos. A publicação considera apenas URLs aprovadas, seleciona uma por grupo, preserva atributos EXTINF usuais e logos (sem URLs com indícios explícitos de credenciais privadas), reúne categorias e não expõe alternativas não aprovadas. Metadados de fontes distintas podem divergir; não há teste de resolução, saúde ou reprodução. Manifests HLS individuais, URLs não HTTP(S), arquivos HTML e entradas inválidas são rejeitados. Opções privadas de player, cabeçalhos e o EPG global das listas de terceiros não são exportados; streams que dependem delas podem não tocar.

## Publicar de forma estável (GitHub Pages)

1. Crie um repositório novo, preferencialmente público **somente para código/configuração autorizada**, com nome `iptv-unifier`. Nenhum repo existente precisa ser alterado.
2. Em Settings > Pages, selecione GitHub Actions como fonte de publicação.
3. O deploy está habilitado por padrão após a configuração do Pages. Para pausá-lo, configure a variável `PUBLISH_ENABLED` como `false` em Settings > Secrets and variables > Actions > Variables.
4. Após revisar as fontes configuradas, execute Actions > IPTV - atualizar e publicar > Run workflow.
5. Veja o relatório de fontes no artifact e confirme o deployment. A rotina também roda a cada seis horas (UTC, sujeito a atrasos do GitHub).

Endereço esperado (não existe antes do primeiro deploy bem-sucedido): `https://<usuario>.github.io/iptv-unifier/tv.m3u`. Categorias: `news-tv.m3u`, `sports-tv.m3u` etc., quando existirem canais autorizados. Para encurtar, use nome curto de repo ou domínio próprio configurado no Pages. Um encurtador HTTP pode funcionar, mas depende do player aceitar redirecionamentos; prefira a URL direta. GitHub Pages gratuito pode exigir repositório público; não coloque segredos no repo.

O workflow só envia arquivos estáticos e relatório agregado. Sem fontes confiáveis ou aprovações cadastradas, publica apenas a página de status e o relatório, não um M3U vazio. Se alguma URL individualmente aprovada faltar ou uma fonte inicial confiável falhar, não implanta. Não substitui automaticamente uma URL autorizada por outra não revisada. O Pages mantém o último deploy bem-sucedido; se desejar revogar imediatamente um conteúdo, despublique o Pages enquanto corrige a lista.

[Documentação oficial GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages).

## EPG (v0.3)

A rotina também lê `epg_sources.json` e gera `epg.xml`, `epg.xml.gz` e `epg-attribution.txt` somente quando existem programas de canais autorizados, com correspondência de ID exata ou nome e país não ambíguos. O M3U recebe `x-tvg-url` e `url-tvg` automaticamente quando a URL pública foi configurada e o guia existe. O relatório mede cobertura e falhas. Não há horários inventados.

### XMLTV

A configuração inclui fontes públicas documentadas para uso por aplicações (FreeEPG e Teleonline). Delas são importados somente títulos e horários factuais, não sinopses, imagens ou dados editoriais; a licença integral dos dados a montante não foi confirmada. Não confunda acesso público com autorização de redistribuição integral. Para novas fontes, registre a evidência e a licença ou a limitação de uso. Campos: `id`, `url` (HTTPS), `hosts` (lista de hosts autorizados, incluindo redirects), `evidence`, `license` e opcional `aliases` (ID da fonte → tvg-id exato da playlist). Aceita XML e gzip; normaliza horários para UTC, elimina duplicações por canal/início e limita a janela a três dias. Cada canal fica com a fonte que fornece mais duração válida dentro da janela, usando a ordem configurada como desempate. Não junta grades sobrepostas de fontes distintas. As opções `match_variants`, `match_names`, `country` e `facts_only` permitem associar variantes técnicas SD/HD do mesmo ID, nomes exatos com país (sem aproximação ou remoção de região), e limitar os campos a títulos e horários. A cobertura por país e fonte aparece no relatório.

### TVmaze

A [API TVmaze](https://www.tvmaze.com/api) disponibiliza dados em CC BY-SA 4.0, com crédito e ShareAlike. A integração usa apenas episódios com horário e duração informados e a rede linear correspondente. Cobertura não equivale à programação completa; não inclui automaticamente esportes, filmes, notícias ou reprises. Configure `tvmaze.mappings` com `country` (ISO de duas letras), `network_id` (ID numérico da rede), `tvg_id` (ID exato do canal aprovado, incluindo sufixo @ quando existir) e `evidence` (prova da correspondência da rede). Os mapeamentos manuais começam vazios. Com auto_match habilitado, o índice global futuro da TVmaze associa automaticamente somente nomes normalizados exatos de redes lineares com o mesmo país e um único tvg-id candidato. Não há aproximação por similaridade; casos ambíguos ficam sem associação. Registros manuais têm precedência.

O projeto não presume que a licença do código do IPTV-ORG EPG conceda direito de republicar todos os dados coletados por suas ferramentas. Para usar um XMLTV produzido por terceiros, revise a licença dos dados de origem e inclua apenas fontes compatíveis. Conteúdo TVmaze transformado no guia fica sob CC BY-SA 4.0 com atribuição no XML, arquivo de créditos e links de origem.

```sh
python3 merge.py --public-base https://t3lo5.github.io/iptv-unifier --review .review
```

O Pages publica inicialmente o relatório e a página de status quando ainda não há canais de fontes confiáveis. Não há lista ou EPG fictícios. A pasta `public/` é saída descartável; use uma pasta limpa para cada compilação local.
