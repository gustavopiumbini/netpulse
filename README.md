# NetPulse

Painel local para acompanhar ping ICMP, perda, latência e uma porta TCP opcional por host. A interface em português tem temas preto e branco.

## Executar no Windows

Requisitos: Python 3.10+, Node.js 20.19+ ou 22.12+ e npm. Execute os comandos no diretório `netpulse`.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8765
```

Abra [NetPulse](http://127.0.0.1:8765). Em Linux, use o Python do ambiente virtual, o comando `npm` e instale o `ping` do iputils. A lista de vizinhos do sistema é específica do Windows.

## Usar o painel

- Cadastre um IP ou domínio e, opcionalmente, uma porta TCP. A primeira rodada entra na fila imediatamente. As rodadas periódicas ocorrem a cada 60 segundos, com até oito hosts em paralelo.
- O ICMP envia três pings. A latência média usa apenas as respostas recebidas. Tempos do Windows reportados como `<1 ms` entram como 0,5 ms. A perda representa a porcentagem de tentativas sem resposta.
- A disponibilidade ICMP mede as rodadas com pelo menos uma resposta. A disponibilidade TCP mede as rodadas em que a porta aceitou conexão. Erros de medição são excluídos do respectivo cálculo. O TCP verifica a conexão com a porta. Para verificar o funcionamento de uma aplicação, é preciso consultar a própria aplicação.
- O histórico fica em `netpulse.sqlite3`. Ao remover um host, suas medições também são removidas. O gráfico agrupa medições próximas em médias para manter a leitura por período.
- Em **Hosts**, busque por nome, IP ou porta e filtre pelo resultado do ICMP. Você pode verificar um host individualmente ou renomeá-lo mantendo o histórico.
- Em **Alertas**, acompanhe ocorrências TCP. A terceira falha TCP consecutiva abre um alerta e a primeira conexão aceita registra a recuperação. Erros de medição interrompem a sequência de falhas. O painel mostra o ICMP atual e o tempo entre a detecção e a recuperação.
- No histórico de desempenho, **CSV** exporta as rodadas do host e do período selecionados, com horário UTC e uma linha por medição. O arquivo usa ponto e vírgula e vírgula decimal.
- Em **Dispositivos**, use a descoberta local, consulte os vizinhos conhecidos pelo Windows ou escolha a integração OpenWrt. **Monitorar** preenche o cadastro com o IP do dispositivo.

## Descoberta local no Windows

Em **Dispositivos**, selecione **Descoberta local (ARP)**, escolha uma interface Ethernet ou Wi-Fi e clique em **Descobrir dispositivos**. A busca usa a API de rede do Windows e funciona sem acesso ao painel ou às credenciais do roteador.

A busca cobre somente IPv4 privado em adaptadores físicos conectados. Em redes maiores que /24, o painel identifica o bloco /24 consultado e o prefixo da rede. O estado **MAC resolvido** indica que o Windows obteve a associação IP–MAC, que pode vir do cache. Aparelhos em outra VLAN, isolados pela rede de convidados, adormecidos ou acessíveis só por IPv6 podem não aparecer.

O **Inventário** guarda os aparelhos por MAC, interface e bloco consultado, com apelidos e datas do primeiro e último registro. A **Linha do tempo** mostra os 100 eventos mais recentes da rede selecionada, incluindo novos aparelhos, mudanças de IP, ausências e reaparecimentos. **Não visto** indica ausência na última busca concluída. A disponibilidade do host continua sendo medida pelo ping e pela porta TCP configurada.

No inventário, o apelido manual tem prioridade. O NetPulse tenta identificar o nome pelo IPv4 com DNS reverso e mDNS em segundo plano e guarda o resultado da consulta por 15 minutos para o mesmo conjunto de IPs. A organização do MAC vem do registro IEEE, pode representar a interface de rede e fica vazia para MACs administrados localmente.

Para preparar ou atualizar a base local de organizações, execute `python -m device_identity --update-vendors` no diretório `netpulse` com o `curl` disponível e reinicie o servidor. O download é do registro público completo. A consulta por MAC é feita no próprio computador.

### Descoberta automática e notificações

- Em **Dispositivos**, selecione a rede local por ARP, escolha um intervalo de 1 a 60 minutos e ative a descoberta automática. A configuração fica salva para a interface e o bloco pesquisado. A primeira busca começa logo após ativar. As buscas manuais e automáticas usam a mesma fila e não se sobrepõem.
- Use a coluna **Reconhecimento** para marcar um MAC como conhecido ou desconhecido. A classificação continua salva quando o IP muda e o filtro permite localizar apenas os aparelhos desconhecidos.
- Ative **Notificações do Windows** em Dispositivos ou Alertas. Use **Enviar teste** para conferir o recebimento. O NetPulse envia uma notificação por busca que encontra MACs inéditos no inventário e outra quando abre ou recupera uma ocorrência TCP. A entrega depende das configurações de notificação do Windows.
- Mantenha o processo do servidor em execução para continuar recebendo notificações e fazendo buscas; a aba do navegador pode ser fechada. Os agendamentos e o reconhecimento persistem no SQLite. Os controles começam desativados.

## Integração opcional com OpenWrt

Configure um alias do seu roteador no cliente OpenSSH, com autenticação por chave, chave do host já verificada e acesso à leitura de `/tmp/dhcp.leases` e aos objetos `hostapd.*` do ubus. Defina o alias no PowerShell antes de iniciar o servidor:

```powershell
$env:NETPULSE_OPENWRT_SSH = "meu-roteador"
```

A fonte mostra clientes Wi-Fi associados e autorizados e concessões DHCP IPv4 do arquivo padrão do dnsmasq. Dispositivos com fio aparecem quando têm uma concessão DHCP. A lista DHCP indica IPs atribuídos e pode incluir dispositivos que já saíram da rede. Clientes Wi-Fi sem concessão aparecem com o MAC e sem IP. A consulta é atualizada a cada minuto enquanto a tela está aberta. Em outros roteadores, use os vizinhos do Windows ou o cadastro manual.

## Teste manual com um serviço local

Em um segundo terminal, inicie `python -m http.server 8081 --bind 127.0.0.1`. Cadastre o IP `127.0.0.1` e a porta `8081`. Aguarde os resultados ICMP e TCP. Encerre o servidor de teste e selecione **Verificar agora**. O ping local deve continuar respondendo e a porta TCP deve ficar indisponível.
