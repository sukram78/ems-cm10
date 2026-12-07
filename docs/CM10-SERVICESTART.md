# Från serviceläge till en CM10 med SSH

## Det användaren gör

På referensenheten användes **serviceporten** mot en Linuxdator. Efter att strömmen slagits på hölls serviceknappen inne ungefär en sekund. Därefter gick det att komma åt lagringen från datorn. Det här beskriver arbetssättet på den provade enheten. Utgå från vad som faktiskt visas på datorn för den CM10 som ska installeras.

Anslut enheten, sätt den i serviceläge och ge en AI-assistent med terminalåtkomst tillgång till datorn. En vanlig chatt utan terminalåtkomst kan hjälpa till med stegen, medan en verktygsansluten assistent kan genomföra dem.

## Arbetet assistenten tar över

1. Identifiera CM10:s faktiska lagring. På en Linuxdator kan assistenten jämföra utdata från `lsblk -o NAME,PATH,SIZE,MODEL,TRAN,FSTYPE,MOUNTPOINTS` före och efter anslutningen. Särskilj en hel disk från dess partitioner.
2. Ta en komplett originalbackup från rätt enhet och kontrollera storlek och kontrollsumma. Spara också underlag om kortets enhetsalias och stöd för RS485, nätverk och övrig hårdvara. Originalsystemet på referensenheten hade flera partitioner. En arkiverad kopia kan dessutom innehålla individuella nätinställningar och ska förvaras privat.
3. Välj ett Linux-system som stöder den aktuella hårdvaran och kontrollera att den tilltänkta diskavbildningen är avsedd för den. **Visa identifierad måldisk, kontrollsumman för avbildningen och var backupen finns för användaren före skrivning.** Be om bekräftelse inför flashningen. Om metoden verkligen exponerar eMMC via Compute Modules USB-enhetsläge är [Raspberry Pis instruktion för Compute Module](https://www.raspberrypi.com/documentation/computers/compute-module.html) användbar som referens.
4. Förbered nätverk, användare och en egen SSH-nyckel för den nya enheten. Starta upp den och verifiera att den kommer ut på nätet och att SSH fungerar. Använd användarens nätuppgifter lokalt på enheten.
5. Kontrollera `getconf LONG_BIT`, `python3 --version` och att den avsedda RS485-porten faktiskt syns på enheten. Installera sedan EMS via SSH enligt [installationsguiden](INSTALLATION.md).

Paketet innehåller appen och tjänsterna för EMS. En avbildning för ett nytt operativsystem väljs för den aktuella CM10-enheten. Det går också att börja direkt med [EMS-installationen](INSTALLATION.md) om enheten redan har rätt Linuxmiljö, nätverk och SSH.

## Startprompt att klistra in till assistenten

> Min CM10 är ansluten till datorn via serviceporten och jag har satt den i serviceläge. Du har terminalåtkomst till datorn. Läs README, AGENTS.md och docs/CM10-SERVICESTART.md i EMS-paketet. Identifiera enheten skrivskyddat och ta backup. Visa mig måldisk, avbildning och backup före flashning. Förbered därefter Linux, nätverk och SSH för den här enheten och installera EMS via SSH enligt guiden. Börja i förhandsvisningsläge. Be mig om de anläggningsvärden och lokala uppgifter du behöver, och visa att RS485, Nord Pool, Solcast och Load First vid tom historik fungerar.
