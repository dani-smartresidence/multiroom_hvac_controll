# Room Climate Portal

Fiecare cameră primește un cod QR. Scanat, el deschide o pagină pe telefon (în română, cu engleză la o
atingere, luminoasă sau întunecată după telefon) unde ocupantul vede temperatura live, schimbă ținta în
limitele permise și vede evenimentele următoare ale camerei, cu ora la care începe preîncălzirea pentru
fiecare. Totul vine din Home Assistant; add-on-ul nu ține un program propriu.

Pagina de administrare se deschide din bara laterală HA, la **Încălzire camere**, și are trei tab-uri:
**Camere** (coduri QR, PIN-uri, termostate), **Instalație** (centrale, circuite, estimări, comanda
încălzirii) și **Jurnal încălzire** (rulări măsurate, estimat față de realitate).

Pagina se actualizează singură: tab-ul deschis se reîncarcă la fiecare 10 secunde (Jurnal încălzire la 30),
cât timp pagina e vizibilă, și imediat când revii la ea. Se redesenează doar rândurile și cardurile care s-au
schimbat, cu o evidențiere scurtă. Un rând pe care îl modifici (un câmp atins în ultimele 15 secunde sau o
valoare scrisă și nesalvată) așteaptă până termini.

## 1. Pregătește Home Assistant (o dată pentru fiecare cameră)

| Ce | Cum |
| --- | --- |
| Zonă (Area) | O zonă pentru fiecare cameră (Setări → Zone). Pune pe ea eticheta **`qr_room`**. |
| Termostat | Entitatea `climate` a camerei, asociată acelei zone (direct sau prin dispozitivul ei). |
| Calendar | Un calendar pentru fiecare cameră în zonă, de exemplu un Local Calendar `calendar.camera_204`. |
| Preîncălzire | Se setează din administrare: **Pentru toate camerele → Preîncălzire pentru toate** (120 min implicit) și, pe cameră, câmpul „Pornește cu … min înainte de evenimente” din tab-ul **Program** al camerei. Helper-ele de preîncălzire din HA nu mai sunt citite. |
| Umiditate (opțional) | Orice senzor de umiditate din zonă apare automat. |

Descrierea unui eveniment poate avea o linie opțională:

```
target: 22          # temperatura țintă a evenimentului (altfel opțiunea „Ținta implicită a evenimentelor”)
```

Calendarul nu stabilește preîncălzirea: o linie `precondition: 60` într-un eveniment e ignorată. Schimb-o
din pagina de administrare.

## 2. Configurează add-on-ul

- **public_url**: adresa HA fără cale, de exemplu `https://ha.voxdomini.ro`.
- **base_path**: `/camera` (implicit). Codurile QR duc la `https://ha.voxdomini.ro/camera/<cod>`.
- **trust_proxy_headers**: pornește-l când în față e un reverse proxy (vezi secțiunea 3), ca limitările
  de modificări și blocările de PIN să vadă adresa reală a fiecărui telefon.
- **min_temp / max_temp / temp_step**: limitele pentru oaspeți (se pot schimba pe cameră în `rooms.yaml`). `temp_step`
  (implicit 0,1 °C) e pasul butoanelor − / + de pe pagina camerei. Din administrare temperaturile se setează
  mereu cu pasul 0,1 °C, oricare ar fi `temp_step`.
- **default_language**: `ro` sau `en`.
- **pin_remember_hours / pin_max_attempts / pin_lockout_minutes**: comportamentul PIN-ului (PIN-urile se setează din administrare).
- **publish_precondition_sensors**: creează `sensor.<area_id>_next_precondition` (timestamp) cu
  atributele `target_temperature`, `event_summary`, `event_start`, `climate_entity`.

**Text la printare**: linia de sub fiecare cod QR pe foaia printată. Se setează pentru toate camerele cu
**Pentru toate camerele → Text la printare pentru toate** (implicit „Scanează- Termostat”) sau pe cameră cu
**Modifică**, lângă „Text la printare” în tab-ul **Acces oaspeți** al camerei.

Setări pe cameră: copiază `rooms.example.yaml` în `/addon_configs/<id>_room_climate_portal/rooms.yaml`.

## 3. Publică paginile sub domeniul HA (același port 443)

Add-on-ul servește tot ce e sub `/camera` pe portul lui 8080. Ce răspunde pe 443 pentru
`ha.voxdomini.ro` trimite `/camera/` acolo și restul la HA, ca până acum.
Ca destinație folosește **Hostname**-ul add-on-ului din pagina lui Info (de exemplu
`a0d7b954-room-climate-portal`); merge și IP-ul din rețea al HA Green, cu portul 8080.

### Cu add-on-ul oficial „NGINX Home Assistant SSL proxy” (merge pe HA Green)

1. Creează `/share/nginx_proxy_default_camera.conf` (add-on-ul Samba sau File editor):

   ```nginx
   location /camera/ {
       proxy_pass http://<add-on hostname>:8080;
       proxy_http_version 1.1;
       proxy_set_header Host $host;
       proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
       proxy_set_header X-Forwarded-Proto $scheme;
       proxy_buffering off;          # actualizări live (Server-Sent Events)
       proxy_read_timeout 1h;
   }
   ```
2. În configurația add-on-ului NGINX setează `customize: active: true` (modelul implicit
   `nginx_proxy_default*.conf` preia fișierul) și repornește add-on-ul NGINX.
3. În acest add-on setează `trust_proxy_headers: true`.

Dacă HA face acum singur HTTPS (`ssl_certificate` sub `http:` în configuration.yaml, cu routerul
trimițând 443 → 8123), trecerea la add-on-ul NGINX înseamnă: îl instalezi cu domeniul tău și fișierele
de certificat din `/ssl`, ștergi liniile `ssl_*` din `http:`, adaugi `use_x_forwarded_for: true` și
`trusted_proxies: [172.30.33.0/24]` sub `http:`, repornești HA și trimiți portul 443 al routerului la
portul 443 al HA Green.

### Cu add-on-ul Cloudflared (Cloudflare Tunnel)

Nu e nevoie de NGINX. Setează `trust_proxy_headers: true` în acest add-on.

- **Tunel administrat din dashboard-ul Cloudflare** (add-on-ul Cloudflared are `tunnel_token`):
  Zero Trust → Networks → Tunnels → tunelul tău → Public Hostname → **Add a public hostname**:
  subdomeniu `ha`, domeniu `voxdomini.ro`, cale `camera/*`, serviciu **HTTP** `172.30.32.1:8080`.
  Intrarea trebuie să fie **deasupra** intrării existente `ha.voxdomini.ro` (regulile se potrivesc de sus în jos).
- **Tunel administrat chiar de add-on** (fără `tunnel_token`): add-on-ul nu poate adăuga o regulă pe cale
  pentru hostname-ul HA. Folosește un subdomeniu, în opțiunile add-on-ului Cloudflared:
  `additional_hosts: [{hostname: camera.voxdomini.ro, service: "http://172.30.32.1:8080"}]`,
  și setează `public_url` al acestui add-on la `https://camera.voxdomini.ro`.

`172.30.32.1` e mașina HA văzută din add-on-uri, unde e publicat portul 8080 al acestui add-on.
Dacă `cloudflared` rulează pe alt calculator (nu ca add-on HA), folosește IP-ul din rețea al mașinii HA,
de exemplu `http://192.168.1.50:8080`.

### Cu accesul de la distanță Nabu Casa

Nu se poate: adresa Nabu Casa ajunge doar la HA. Folosește una dintre variantele de mai sus.

## 4. PIN (opțional)

În tab-ul **Camere**, la **Acces oaspeți**, fiecare cameră are **Setează PIN / Schimbă / Șterge**, iar
**Pentru toate camerele → Același PIN peste tot** pune (sau șterge, dacă îl lași gol) același PIN peste tot. Cu PIN, telefonul îl
cere o dată și îl ține minte `pin_remember_hours`; schimbarea PIN-ului deconectează toate telefoanele din
acea cameră. După `pin_max_attempts` încercări greșite, telefonul e blocat `pin_lockout_minutes`, iar o
cameră acceptă cel mult 50 de încercări greșite pe oră, în total.

## 5. Pornește preîncălzirea la ora afișată

Importă blueprint-ul `blueprints/automation/room_precondition.yaml` din acest repository și creează câte o
automatizare pentru fiecare cameră (senzorul de preîncălzire + termostatul). Ea pornește exact la ora
afișată pe pagină, așa că pagina și încălzirea nu se contrazic.

## 6. Încălzire manuală și perioade planificate

Camerele fără eveniment în calendar se pot încălzi și din pagina camerei:

- **Pornește încălzirea** pentru 1 h, 2 h sau 4 h, sau **până la** o oră aleasă. Schimbarea temperaturii
  cu − / + pornește și ea încălzirea manuală (și repornește un termostat oprit).
- Implicit, încălzirea manuală **se oprește singură după 2 ore** (`hold_default_minutes`). Cât timp
  merge, oaspetele poate adăuga +30 min / +1 h, poate alege altă oră de final sau o poate opri. O perioadă
  durează cel mult `hold_max_hours` (12 h).
- **Planifică o perioadă**: de la–până la, în următoarele 24 h, cu temperatura ei (cel mult 4 pe cameră).
  Pornește și se oprește singură și apare pe pagina Program.
- Același bloc, **Încălzire manuală**, există și în administrare (Camere → camera → Încălzire), cu pasul
  0,1 °C și fără limita de modificări a oaspeților; acolo poți schimba și temperatura unei încălziri pornite.
- La final, termostatul revine la **setările camerei din administrare** (vezi mai jos). Dacă în acel
  moment camera are un eveniment în preîncălzire sau în desfășurare, nu se schimbă nimic, ca evenimentul
  să-și păstreze încălzirea.

### Setările camerei (administrare)

Temperatura, modul și presetul setate pentru o cameră în administrare (blocul **După evenimente și încălzire
manuală**) sunt ținute minte ca setările camerei. Cu preset și temperatură, la revenire se trimite întâi
presetul, apoi temperatura, așa că temperatura aleasă aici câștigă față de ținta presetului din termostat.
Cât timp rulează o încălzire manuală, modificările de aici doar se salvează. Când
se termină o perioadă manuală, o perioadă planificată sau un eveniment din calendar (sau un eveniment e
șters în timp ce rulează), termostatul revine la ele, de exemplu *Oprit* sau *Încălzire 18 °C*. Camerele
pe care nu le-ai setat sunt oprite (`hold_end_action: off`) sau puse la `setback_temp`
(`hold_end_action: setback`). Oprește `restore_after_events` dacă automatizările tale se ocupă deja de
sfârșitul evenimentelor.

Pentru centralele în modul **Activ**, la începutul preîncălzirii unui eveniment add-on-ul pune termostatul
camerei pe ținta evenimentului (presetul Încălzire, unde există), ca pagina camerei să arate pentru ce se
încălzește. La final revine la setările camerei.

Perioadele sunt salvate în `/data/holds.json` și rămân după reporniri și actualizări.

## 7. Coduri personalizate

Implicit, linkul fiecărei camere se formează din etaj și nume, de exemplu zona *D01 - Sala sport* de pe
etajul *Demisol* → `https://camera.voxdomini.ro/room/demisol-d01-sala-sport` (fără diacritice, cu litere
mici; se adaugă un număr dacă două camere ar primi același link). Codul se fixează când camera e văzută
prima dată, așa că redenumirea zonei nu strică codul QR printat; **Cod ușor de citit** îl reface din
numele actual. Linkurile ușor de citit sunt ușor de ghicit, așa că pune PIN acestor camere sau setează
`readable_codes: false` ca să folosești un cod aleator de 22 de caractere. **Cod personalizat** îți
permite să-l alegi, de exemplu `sala-102` → `https://camera.voxdomini.ro/camera/sala-102`. Codurile
trebuie să fie unice și să aibă 4–64 de litere, cifre, `-` sau `_`. Un cod scurt sau ușor de ghicit (cum
e numărul camerei) poate fi încercat de oricine, așa că pune PIN acestor camere. **Cod aleator nou**
înlocuiește un cod personalizat cu unul aleator. Orice schimbare oprește codul printat vechi.

## 8. Printează codurile QR

Deschide **Încălzire camere** din bara laterală HA. Tab-ul **Camere** listează camerele pe etaje, fiecare
cu ce face acum, într-o singură frază și o culoare: **încălzește** (portocaliu), **pornește** curând
(galben, cu ora), **așteaptă** (albastru), **problemă** (roșu, de exemplu fără calendar sau termostat
indisponibil) sau **nu se încălzește** (gri). Lângă ea: temperatura camerei → ținta de acum și următorul
eveniment cu ora de preîncălzire. Cele patru căsuțe de sus numără camerele din fiecare stare și filtrează
lista; dedesubt se caută, se alege etajul și se filtrează după PIN sau încălzire manuală. Implicit
(**Evenimente întâi**), camerele cu un eveniment în calendar apar sus, în grupul **Cu eveniment**, în
ordinea în care pornesc (cele în desfășurare primele), iar restul rămân pe etaje dedesubt; **Pe etaje**
revine la lista doar pe etaje.

Un clic pe o cameră o deschide (pe calculator în dreapta listei, pe telefon pe tot ecranul, cu **‹** sau
butonul Înapoi ca să revii la listă). Toate setările camerei sunt pe aceeași pagină, în cinci secțiuni, fiecare
cu un rezumat sub titlu (de exemplu „Confort 21,5 · Eco 14 · după: Încălzire 18°”); bara de sus doar derulează
la secțiune:

- **Acum**: **Încălzire manuală** (pornește acum sau programează o perioadă).
- **Program**: următoarele evenimente din calendar, cu ținta și ora de preîncălzire, și minutele de
  preîncălzire ale camerei.
- **Temperaturi**: **Confort** (ținta evenimentelor), **Eco** (ținută între evenimente) și setările la care
  revine camera după evenimente și încălzire manuală (temperatură, mod, preset).
- **Instalație**: modul de încălzire, centrala, circuitul, robinetul și senzorul de temperatură, aceleași ca
  în Instalație → Camere și senzori.
- **Acces oaspeți**: codul QR și linkul (se deschide cu un clic, sau cu **Deschide pagina**; **Copiază
  linkul**), codurile (personalizat, ușor de citit, aleator nou), PIN-ul, **Doar vizualizare** și textul la printare.

Pe calculator secțiunile stau pe două coloane; pe telefon, Instalație și Acces oaspeți sunt pliate (rezumatul
rămâne vizibil).

**E destul de cald?** Cât timp camera se încălzește pentru un eveniment în desfășurare, primul lucru pe pagina
camerei (în administrare și pe pagina din codul QR) e butonul **Oprește până la** finalul evenimentului (sau
**Doar 1 h**). Camera nu mai cere căldură, iar termostatul revine la setările de după evenimente. Pornește singură
dacă temperatura scade cu 2 °C sub ținta evenimentului; următorul eveniment se încălzește normal. **Pornește din
nou** anulează oprirea. Modificări arată cine a oprit-o (oaspeți sau administrare). Camerele cu **Doar
vizualizare** nu au butonul. Cu centrala pe Simulare, automatizările HA pot porni termostatul din nou.

**Numele oaspetelui și jurnalul camerei.** Pagina din codul QR are câmpul obligatoriu **Numele dvs.**: fără el,
nicio modificare (temperatură, încălzire manuală, Eco / Încălzire, oprire) nu se trimite. Numele se ține minte pe
telefon și apare în **Modificări** (coloana **Cine**) și pe pagina camerei. Modificările din administrare apar cu
numele utilizatorului Home Assistant. Secțiunea **Jurnal · cine a pornit încălzirea** din pagina camerei arată
când a pornit și când s-a oprit încălzirea și de ce: evenimentul (cu numele lui), preîncălzirea, încălzirea
manuală (cu numele celui care a pornit-o: oaspete sau admin), o perioadă programată, Eco sau temperatura minimă
dinaintea unui eveniment. Oprirea se scrie după 20 de minute fără niciun motiv de încălzire, ca pornirile și
opririle scurte ale termostatului să nu umple jurnalul; „E destul de cald” se scrie imediat. Sub titlul camerei,
**Încălzește pentru …** arată motivul de acum. **Toate modificările camerei** arată și restul modificărilor.

Acțiunile pentru toate camerele (PIN, preîncălzire, text la printare, doar vizualizare, recitirea camerelor
din HA) sunt în meniul **Pentru toate camerele**. Jurnalul modificărilor are tab-ul lui, **Modificări**.
Pe telefon, tab-urile sunt în bara de jos a ecranului.

**Printează codurile QR** dă o foaie A4 (sau doar camerele afișate, cu **Printează afișate**); **Cod
aleator nou** înlocuiește codul unei camere (eticheta veche nu mai funcționează imediat, paginile deschise
se închid).

## 9. Instalația și jurnalul de încălzire

Tab-ul **Instalație** are trei sub-tab-uri:

- **Centrale**: câte un card pe centrală, cu ce face acum într-o frază și o culoare (pornit, ar porni în
  simulare, oprit · pornește la …, indisponibil), butoanele **Simulare / Activ**, o bară cu următoarele
  24 h (preîncălzirea hașurat, evenimentele plin) și camerele ei cu temperatura lor. **Detalii** deschide
  centrala (pe calculator sub carduri, pe telefon pe tot ecranul, cu tab-urile Acum / Camere / Comandă):
  graficul ultimelor 24 h, ora estimată de pornire pentru fiecare cameră cu eveniment, camerele și etajele
  ei, decizia controlerului, testul și automatizările preluate.
- **Camere și senzori**: tabelul de mai jos.
- **Setări comune**: valorile din configurație (antiîngheț, histerezis, oprire anticipată…) explicate, și
  ce oră de pornire folosesc paginile camerelor. Camerele sub pragul de antiîngheț apar sus, cu roșu.

**Camere și senzori** leagă fiecare cameră de circuitul care o încălzește, de robinetul ei
(un switch pe distribuitor, dacă are) și de senzorul ei de temperatură. Valorile marcate *ghicit* vin din
zona camerei: un switch `*_relay` devine robinetul, senzorul de temperatură al zonei devine senzorul.
Alege o valoare ca s-o păstrezi, alege „–” ca să revii la ce a fost ghicit. **Încălzire** stabilește dacă
o cameră urmează evenimentele din calendar, e ținută doar la Eco (fără evenimente) sau nu se încălzește deloc.

Lista **Camere și senzori** arată pentru fiecare cameră doar numele, ținta de confort și temperatura de acum;
**Setări** deschide legăturile ei. Implicit sunt afișate doar camerele de pe un circuit pornit; **Toate**,
**Fără circuit** și **Cu probleme** schimbă filtrul, iar căutarea găsește după cameră, etaj, centrală,
circuit, robinet sau senzor. Filtrul, căutarea și camerele deschise rămân până închizi pagina.

Fiecare cameră e legată implicit de circuitul centralei etajului ei: centrala încălzește camerele de pe
etajele alese la **Etajele ei** (Centrale → Detalii → Camere) (implicit Parter → `parter`, Etaj 1 → `etaj1`,
Demisol → `demisol`, iar Sala Plen încălzește Sala Mare și P07). Un etaj aparține unei singure centrale, iar
alegerea făcută pe o cameră rămâne prioritară. Senzorii centralelor și senzorul de exterior nu sunt niciodată
ghiciți ca temperatură a camerei.

Centralele se creează la prima pornire și se salvează în `/data/topology.json`. Se folosește doar primul
circuit al fiecărei centrale: `climate.sala_plen1`, `climate.parter1`, `climate.etaj1` și
`climate.demisol1`. Add-on-ul arată fiecare circuit cu numele lui din HA (un nume setat în registrul de
entități are prioritate). Un circuit e considerat pornit cât timp presetul lui e `Winter` sau
`heat_request` e peste 0.

Add-on-ul înregistrează temperaturile camerelor, temperatura de afară (`outdoor_sensor`), fiecare circuit
și fiecare robinet în `/data/heating.db` (SQLite): un rând la fiecare schimbare, cel puțin unul la 10
minute. Rândurile mai vechi de 120 de zile devin medii pe 15 minute. Tab-ul **Jurnal încălzire** listează
rulările măsurate din ele:

| Rulare | Ce se măsoară pentru fiecare cameră |
| --- | --- |
| Încălzire (de la pornirea circuitului până la oprire, cel mult 8 h) | temperatura de pornire, timpul mort până la +0,2 °C, viteza de încălzire în °C/h, timpul până la temperatura de confort, temperatura de afară, câte circuite ale centralei erau pornite |
| Răcire (circuit oprit cel puțin 2 h) | constanta de timp τ în ore: cât de repede pierde camera căldura spre exterior |

Adaugă o notă unei rulări ca să marchezi un test, de exemplu „Test A, un circuit”.

## 10. Ora estimată de pornire

În Instalație → Centrale → **Detalii**, coloana **Ora estimată de pornire** are câte un card pentru fiecare
cameră legată de centrală care are un eveniment cu oră în viitor, în ordinea pornirii. Cardul arată când
trebuie pornit circuitul pentru ea și cum e calculată ora:

```
preîncălzire = timp mort + (țintă − temperatura camerei la pornire) ÷ viteza de încălzire + 15 min rezervă
```

- **Timpul mort și viteza de încălzire** vin din rulările de încălzire ale camerei din Jurnal încălzire.
  Dacă nu are, se folosesc rulările altor camere de pe același circuit. Fără nicio rulare, valorile
  implicite sunt 40 min și 1,5 °C/h. Eticheta arată câte rulări s-au folosit.
- **Centrală împărțită**: când alte circuite ale aceleiași centrale încălzesc în același timp, puterea
  centralei se împarte (2 circuite: 67 % fiecare, 3 circuite: 50 %), deci pornirea se mută mai devreme.
- **Temperatura de afară**: cu cel puțin 5 rulări răspândite pe cel puțin 4 °C de temperatură exterioară,
  viteza urmează și temperatura de afară.
- **Răcirea până la pornire**: după ce camera are un τ dintr-o rulare de răcire, estimarea prezice cât
  se răcește camera până pornește circuitul.
- **Ținta**: linia `target:` a evenimentului, altfel temperatura de confort a camerei din tab-ul
  Instalație, altfel `default_target_temp`.
- **Preîncălzirea folosită acum**: timpul fix folosit efectiv de preîncălzire, pentru comparație.

Tab-ul **Jurnal încălzire** se încheie cu **Estimat față de realitate**: ultima estimare făcută înainte de
ora estimată de pornire a fiecărui eveniment, apoi, după eveniment, când a pornit de fapt circuitul,
temperatura camerei la începutul evenimentului și când a ajuns camera la țintă.

## 11. Comanda încălzirii (comutarea circuitelor)

Fiecare card din Instalație → **Centrale** are butoanele pentru unul din patru moduri:

- **Simulare** (implicit): add-on-ul decide în fiecare minut ce ar face cu circuitul și arată decizia
  („Ar porni: preîncălzire pentru Sala Mare”). Nu se trimite nimic la HA.
- **Activ**: add-on-ul comută circuitul (presetul `Winter` ca să pornească, `Summer` ca să oprească) și
  robinetele (switch-urile) camerelor de pe el.
- **Termostate**: pentru camerele în care termostatul (ESPHome) își comandă singur releul și cere căldură de
  la centrală. Add-on-ul nu mai comută circuitele și robinetele acestei centrale, ci setează doar termostatul
  fiecărei camere: ținta evenimentului de la ora de preîncălzire a camerei (fixă sau estimată), apoi, după
  eveniment sau după încălzirea manuală, **Eco**-ul camerei, dacă are unul (altfel setările ei de după
  evenimente). Când setezi Eco pe o cameră, se aplică imediat pe termostat dacă nu rulează nimic în ea.
  Încălzirea manuală, „E destul de cald” și jurnalul merg ca pe Activ. Ce schimbă cineva direct pe termostat
  rămâne așa: add-on-ul nu se mai bate cu el. Deciziile pe circuite se calculează în continuare (pentru
  afișare și pentru învățarea orelor de pornire), dar nu se trimit. Automatizările preluate sunt oprite, ca pe Activ.
- **Blocat** (mentenanță): toate circuitele centralei rămân pe `Summer`, robinetele închise și termostatele camerelor ei oprite (ca să nu ceară căldură singure), orice ar
  cere evenimentele, Eco, încălzirea manuală sau oaspeții. Dacă cineva pornește un circuit din panoul
  centralei sau din Home Assistant, add-on-ul îl oprește din nou la următoarea verificare (în cel mult un
  minut, fără așteptarea `min_switch_minutes`), scrie „Pornită din afară cât e blocată” în Modificări și
  trimite o notificare. Automatizările preluate rămân oprite, ca pe Activ. Paginile camerelor (administrare
  și codul QR) arată **mesajul de mentenanță** al centralei (Instalație → centrala → Detalii, sau la
  apăsarea pe Blocat) și oaspeții nu mai pot schimba nimic. Antiînghețul rămâne doar alertă. Add-on-ul vede
  doar ce apare în Home Assistant: o pornire din panou care nu schimbă presetul circuitului în HA, sau una
  făcută cât add-on-ul sau HA sunt oprite, nu poate fi împiedicată.
  Un termostat pornit cât centrala e blocată (de pe dispozitiv sau din HA) e oprit din nou la următoarea
  verificare, cu notificare. La deblocare, fiecare cameră revine la evenimentul în desfășurare sau în
  preîncălzire, la încălzirea manuală pornită, altfel la Eco sau la setările ei.

Un circuit pornește pentru:

| Motiv | Când |
| --- | --- |
| Preîncălzire | De la ora estimată (secțiunea 10) până la eveniment, până ajunge camera la țintă |
| Eveniment | Cât timp rulează un eveniment într-o cameră de pe circuit: la țintă − `hysteresis_minus` pornește, la țintă + `hysteresis_plus` se oprește. O cameră fără senzor se încălzește tot evenimentul. |
| Eco | Fără eveniment, camera ajunge la temperatura setată la Camere → **Eco** − `hysteresis_minus` (se oprește la Eco + `hysteresis_plus`) |

Altfel se oprește, și comută cel mult o dată la `min_switch_minutes` (implicit 10).

**Histerezisul are două părți** (Setări → Add-on-uri → Room Climate Portal → Configurare), aplicate la
evenimente, preîncălzire, încălzire manuală și Eco:

- `hysteresis_minus` (implicit 0,3): pornește când camera ajunge la țintă − această valoare.
- `hysteresis_plus` (implicit 0,3): se oprește când camera ajunge la țintă + această valoare. **Pune o valoare
  negativă** pentru camerele cu inerție mare, care se mai încălzesc după ce centrala se oprește: cu
  `hysteresis_minus: 1` și `hysteresis_plus: -0.5`, pentru 22 °C circuitul pornește la 21 °C și se oprește la
  21,5 °C, iar căldura rămasă în calorifere duce camera spre 22 °C fără să o depășească.
- Punctul de oprire trebuie să fie peste cel de pornire (`hysteresis_plus` > −`hysteresis_minus`); altfel
  add-on-ul îl ridică la 0,1 °C peste pornire. Valorile alese apar la Instalație → Setări comune.

**Antiîngheț = doar alertă.** `frost_temp` (implicit 10 °C) nu pornește nicio centrală. O cameră încălzită
care scade sub el apare cu roșu (Camere: „Sub antiîngheț”, Instalație: banda roșie de sus, temperatura
camerei) și primești o notificare, cel mult o dată la 6 ore pe cameră. Ca o cameră să fie ținută caldă
între evenimente, setează-i **Eco**; fără Eco, între evenimente centrala nu pornește pentru ea. Robinetul unei camere e deschis doar cât timp camera lui are nevoie de căldură.

### Înainte să pui o centrală pe Activ

1. **Automatizări preluate.** La *Alege automatizările*, bifează fiecare automatizare HA care comută acest
   circuit. Pentru Sala Plen azi: *Sala Mare - termostat Zone1*, *Sala Mare - termostat oprit, Zone1 pe
   Summer*, *HVAC sala plen - smart start/resume*. *Climate - Winter at night, Summer in the morning*
   comută toate cele patru centrale: dacă o preiei, se oprește încălzirea ei de noapte și pentru
   centralele rămase pe Simulare. Activ oprește aceste automatizări; Simulare le repornește.
2. **Watchdog.** Creează o automatizare din blueprint-ul `blueprints/automation/heating_watchdog.yaml`
   (importă-l din repository). Add-on-ul publică `sensor.heating_controller_heartbeat` în fiecare minut;
   dacă e mai vechi de 15 minute, watchdog-ul repornește automatizările preluate și afișează o notificare.
   Când add-on-ul pornește din nou și vede pornită una din automatizările lui preluate, trece centrala
   înapoi pe Simulare: pune-o din nou pe Activ din tab-ul Instalație după ce totul e în regulă.
3. **Robinetele de la Parter.** Releele `switch.p0X_…_relay` sunt comandate și de termostatele generice
   `climate.p0X_…_thermostat`. Oprește acele termostate înainte să pui Parterul pe Activ, altfel se bat.

Fiecare comutare făcută de add-on apare în tab-ul Modificări („Controler: … → Winter (preîncălzire, …)”).

## 12. Economie, avertismente, teste și grafice

**Oprire anticipată.** După ce camera are un τ dintr-o rulare de răcire, încălzirea se oprește înainte
de finalul evenimentului, cât timp camera pierde cel mult `coast_drop` °C (implicit 0,5) până la final,
dar nu mai devreme de `max_coast_minutes` (45). Oprirea vine cel mult în a doua jumătate a evenimentului și
niciodată înainte să înceapă, și doar dacă sala a ajuns la țintă (țintă − `hysteresis_minus`); altfel se
încălzește în continuare.

**Calendare care se reîncarcă.** Un eveniment în desfășurare care dispare din calendar e considerat șters abia
după 15 minute, ca un calendar care se reîncarcă și răspunde câteva minute fără evenimente să nu oprească
termostatul. Dacă evenimentul reapare, termostatul primește din nou ținta lui.

**Temperatura minimă de așteptare (setback dinamic).** Înaintea unui eveniment din următoarele
`setback_horizon_hours` (8 h), fiecare cameră e ținută peste un minim: cea mai mică temperatură din
care preîncălzirea încă încape în `max_preheat_hours` (6 h), după timpul mort și viteza învățate (și
prognoză). Minimul nu urcă niciodată cu mai mult de 1 °C peste `setback_temp`: dacă modelul cere mai mult,
evenimentul nu încape oricum în `max_preheat_hours`, iar ținerea camerei aproape de confort ore în șir
doar arde gaz. Mai departe de un eveniment se aplică doar Eco (dacă e setat), deci altfel camera se poate răci cât vrea.

Viteza de încălzire se învață doar din rulările de preîncălzire, eveniment și test: o rulare în care
circuitul a ținut camera la minim sau la Eco nu e o rampă și nu intră în model. Dintre rulările vechi,
salvate înainte ca motivul deschiderii să fie reținut, sunt ignorate cele sub 0,25 °C/h (erau aproape toate de
minim). O preîncălzire lentă, cu motivul salvat, intră în model: atât de repede se încălzește camera.
Detaliile centralei (tab-ul Comandă pe telefon) arată minimul fiecărei camere.

**La timp sau întârziat.** În timpul preîncălzirii, add-on-ul calculează când ajunge camera la țintă din
ce face ea de fapt. Dacă asta e cu mai mult de `late_margin_minutes` (10) după începutul evenimentului,
cardul scrie „întârzie” și primești o notificare pe eveniment.

**Prognoză.** Setează `weather_entity` (de exemplu `weather.forecast_vox_domini`). Estimările și minimul
de așteptare folosesc atunci temperatura prognozată pentru fiecare interval de preîncălzire, nu
temperatura de acum.

**Ora estimată pe paginile camerelor.** În Instalație → **Setări comune**, alege *Ora estimată* ca paginile
camerelor, `sensor.<cameră>_next_precondition` și intervalul „eveniment în desfășurare” să folosească
preîncălzirea estimată a fiecărei camere pentru următorul ei eveniment, în loc de timpul fix. *Timpul
fix* revine la valoarea fixă.

**Senzori în HA**, actualizați în fiecare minut: `sensor.heating_<circuit>_next_start` (timestamp;
cameră, eveniment, preîncălzire, încredere) și `sensor.heating_<circuit>_decision` (open/closed; motiv,
mod, întârziere), de exemplu `sensor.heating_sala_plen1_next_start`.

**Notificările** merg la `notify_service` (de exemplu `notify.iphone`), altfel în panoul de notificări
din HA: preîncălzire întârziată, un circuit care nu a comutat în 5 minute după comandă, un test oprit de
un eveniment și, o dată pe zi, senzorii camerelor legate care sunt offline.

**Teste.** Pe o centrală Activă, *Pornește un test (A, apoi B)* programează, de exemplu diseară la 22:00,
testul A (pornit până camera crește cu 3 °C sau trec 4 h), apoi testul B (oprit 8 h). Rulările făcute în
timpul unui test primesc nota „Test A” sau „Test B” în Jurnal încălzire. Un test e refuzat dacă un
eveniment (cu preîncălzirea lui) cade în timpul lui și se oprește dacă e nevoie de circuit.

**Grafice.** *Ultimele 24 h* pe fiecare circuit și *Grafic* pe fiecare rulare din Jurnal încălzire:
temperatura camerei, temperatura de afară și perioadele în care circuitul a fost pornit.

**Watchdog după repornire.** În automatizarea watchdog, alege la *Automatizări de rezervă* aceleași
automatizări: dacă semnalul de funcționare nu revine în 15 minute de la pornirea Home Assistant, ele sunt
repornite.

## 13. Încălzește și alte camere (evenimente legate)

Pe pagina unei camere (de exemplu P07 - Sala plen) → **Program** → **Încălzește și alte camere**:

- **Evenimente cu organizatorul sau titlul**: de exemplu `001 Serviciu plen`. Se potrivește cu organizatorul
  scris în descrierea evenimentului (linia `Organizator: …`) sau cu un cuvânt din titlu.
- Bifează camerele care trebuie încălzite pentru aceste evenimente. Sunt disponibile camerele pe **După
  evenimentele din calendar**, legate de un circuit; celelalte apar estompate.
- La **Următoarele evenimente care se potrivesc**, fiecare eveniment poate avea propriile camere (bifează doar
  pentru el); **Ca la regulă** revine la camerele bifate sus. Totul se salvează la fiecare bifă.

Fiecare cameră bifată primește evenimentul cu ținta ei (Confortul camerei, altfel ținta implicită) și cu ora ei
de pornire, estimată din senzorul și circuitul ei, ca toate camerele să fie la țintă la începutul evenimentului.
Evenimentul apare și în Programul camerei, cu „pentru evenimentul din P07”.

Aceste evenimente există doar în add-on: nu se scriu în niciun calendar, deci sincronizarea calendarelor (care
le rescrie la 10 minute) nu le poate șterge. Când evenimentul dispare din calendarul sursă, dispar și ele.

**Organizatorul în calendar:** scriptul de sincronizare trebuie să scrie în descrierea fiecărui eveniment linia
`Organizator: <owner_Name>` (din API-ul de rezervări).

## 14. Apartamente (termostatele locatarilor)

Tab-ul **Apartamente** din administrare e pentru cei care locuiesc în apartamente. E separat de încălzirea
clădirii: apartamentele nu apar la Camere și nu sunt legate de centrale, circuite sau calendare.

**Adaugă un apartament:** **Adaugă apartament**, apoi scrie numele și alege termostatul (entitatea `climate.*` din
Local Tuya). ID-ul Tuya al termostatului se găsește singur din Local Tuya; dacă nu, completează-l la **Setări**.
Fiecare apartament primește un cod și un QR al lui (`…/camera/ap/<cod>`) și **PIN-ul implicit 1998**.

**Pagina locatarilor** (din codul QR):

- temperatura din apartament și ținta, cu − / +;
- **Program** (programul săptămânal rulează pe termostat), **Confort** (temperatura lor preferată),
  **Plecat** (o temperatură mai mică, opțional până la o dată, după care revine singur la program) și **Oprit**;
- **Program săptămânal**: 7 zile × 4 perioade (ora de început și temperatura), cu „Copiază la Lu–Vi / weekend /
  toate”. **Salvează pe termostat** îl scrie direct pe termostat, deci merge și când Home Assistant e oprit;
- **Blocare taste** pe termostat și consumul de gaz, dacă l-ai activat.

**Din administrare**, pentru fiecare apartament:

- aceleași comenzi ca locatarii, plus programul săptămânal într-un tabel;
- **Acces locatari**: link, Copiază linkul, Printează QR, Cod nou sau personalizat, PIN (schimbă / scoate), și
  **Activ / Doar vizualizare / Suspendat** (suspendat: pagina arată doar că accesul e suspendat);
- **Protecție la îngheț** (implicit 7 °C): nicio temperatură și nicio perioadă din program nu pot fi sub ea; e
  scrisă și pe termostat (temperatura minimă și antiîngheț). Dacă apartamentul scade sub prag, add-on-ul pornește
  încălzirea la prag și te anunță; dacă locatarul îl oprise, îl oprește din nou când apartamentul are cu 2 °C mai mult;
- **Consum de gaz**: alege senzorii (azi și luna aceasta) și bifează **Arată locatarilor** când vrei să-l vadă.
  Până atunci rămâne ascuns.
- **Jurnal**: cine a schimbat ce (locatar, admin sau automat).

Programul, blocarea tastelor și pragul de îngheț se scriu cu serviciul `localtuya.set_dp` (Local Tuya by
xZetsubou), pe termostatele PNI CT36 PRO (dp 37 program, dp 40 blocare, dp 26 minimul, dp 10 antiîngheț).
Programul afișat e cel salvat ultima dată din add-on (la început, cel din fabrică al termostatului).

## Securitate

- Fiecare cod e un token de 128 de biți care arată aleator (HMAC al unui secret din `/data`); numerele camerelor nu apar niciodată în URL.
- PIN opțional pe cameră, salvat ca hash PBKDF2 cu salt; cookie-ul de deblocare e HttpOnly, SameSite=Strict, limitat la `/camera/`.
- Un cod ajunge doar la termostatul camerei lui și doar la `set_temperature` (plus modul termostatului, dacă e permis).
- Țintele sunt limitate pe server; o modificare pe cameră la 3 s și 60 pe oră pe telefon.
- Fiecare modificare e înregistrată (cameră, vechi → nou, ora, id pseudonim al telefonului) și apare în administrare.
- Paginile pentru oaspeți trimit CSP strict, `no-referrer` și niciun cod de la terți.
