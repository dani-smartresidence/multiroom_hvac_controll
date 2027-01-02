# Changelog

## 0.40.1
- **Telefon: bara de secțiuni din admin nu mai acoperă conținutul.** Cu „Facturare" erau 6 secțiuni într-o grilă de 5:
  „Modificări" trecea pe al doilea rând și bara își dubla înălțimea. Acum stă pe un singur rând, oricâte secțiuni sunt.
- În aplicația Home Assistant (și în HA instalat ca aplicație) bara nu mai plutește deasupra marginii ecranului: acolo
  nu există bară de adresă a browserului care să ascundă ceva, deci nu mai e ridicată.
- Spațiul de sub conținut include și zona sigură a telefonului (bara de gesturi); pagina Facturare și paginile
  camerelor/apartamentelor au spațiu liber jos.

## 0.40.0
- **Locatarii pot vedea și lunile trecute**: pe pagina apartamentului, cardul „Consum de gaz" are un selector de lună
  (luna curentă și cele anterioare cu date) și un tabel „Pe zile" cu gazul (kWh) și costul (RON) din fiecare zi.
  Unitatea de facturare se ia din senzorii `sensor.facturare_*` aleși în admin; se vede doar când „Arată locatarilor"
  e bifat. Locatarul vede numai cifrele apartamentului său.

## 0.39.0
- **Senzori de facturare în Home Assistant**, publicați de add-on la fiecare 5 minute pentru fiecare unitate:
  `sensor.facturare_<apartament1|apartament2|apartament3|garsoniera1|garsoniera2>_gaz_azi` / `_gaz_luna` (kWh gaz
  alocat) și `_cost_azi` / `_cost_luna` (RON), calculați ca pe pagina Facturare.
- **Apartamente → Consum de gaz**: pe lângă Azi / Luna aceasta (kWh) se pot alege și senzorii „Cost azi" și „Cost
  luna aceasta"; pagina locatarului îi arată (în RON, cu 2 zecimale) când „Arată locatarilor" e bifat.

## 0.38.0
- **Facturare din statisticile Home Assistant** (păstrate pe termen lung, cu resetările contoarelor tratate): gazul
  centralei din fiecare zi se împarte după căldura măsurată de contorul fiecărei unități în aceeași zi; luna = suma
  zilelor. Funcționează și pentru lunile de dinainte de instalare, cât timp HA are statistici.
- **Vizualizare pe zile** (comutator Lunar / Pe zile): costul fiecărei unități în fiecare zi; zilele fără căldură
  contorizată sunt marcate (*) și împărțite după ponderea lunii.
- **Factură PDF per unitate** (butonul PDF de pe fiecare rând): sumarul lunii și consumul pe zile, doar pentru acea
  unitate. PDF-ul comun a fost scos.
- Contorizarea proprie din `/data/billing.db` (0.37.0) nu mai e folosită.

## 0.37.0
- **Facturare per unitate** (meniul admin „Facturare”): pentru fiecare apartament și garsonieră, căldura contorizată
  (contoarele de căldură) și partea din gazul centralei „Apartamente Ariston”, cu cost lunar în RON și estimarea
  „acum” (RON/h) din puterea termică curentă. Luna se alege din listă; pagina se reîmprospătează singură pentru luna curentă.
- **PDF**: butonul „Descarcă PDF” generează factura lunii alese (A4, cu diacritice).
- Consumul lunar se adună din momentul pornirii add-on-ului; pentru luna trecută se folosește gazul din senzorul
  Ariston când nu există contorizare proprie. Prețul gazului vine din `number.apartamente_ariston_gas_cost`.
- Dependență nouă: `reportlab`.

## 0.36.1
- **Coduri QR printate ca autocolante rotunde de 30 mm**, cu codul camerei dedesubt: „P01 - Termostat” (codul e
  partea din numele camerei dinainte de „-”; o cameră fără cod își folosește numele). Textul de după cod e cel
  setat în admin („Text sub codul QR”), implicit acum **Termostat**. La fel pentru apartamente.

## 0.36.0
- **Apartamente: istoricul temperaturii.** Pe pagina locatarului (secțiunea Istoric) și în admin (Istoric
  temperatură, în cardul apartamentului): temperatura din apartament, ținta și perioadele în care termostatul a
  încălzit, din istoricul Home Assistant. Perioade: 24 h, 7 zile, 30 de zile, Tot (cât păstrează HA) sau de la o
  dată la alta; la atingere sau hover se văd valorile din acel moment și cât a încălzit în perioada aleasă.
- Admin, Apartamente: buton **Manual** și aici.

## 0.35.4
- **Apartamente: „Schimbă PIN-ul” / „Scoate PIN-ul” și „Cod nou” mergeau greșit.** Clicul era prins și de pagina
  camerelor, care deschidea fereastra de PIN a unei camere numite „remove” (404: Not Found). Acum butoanele din
  Apartamente sunt tratate doar de pagina lor.

## 0.35.3
- **Pe modul Termostate, „încălzește” vine de la termostat.** Circuitul centralei stă mereu pe Winter, așa că
  nu mai spune nimic despre o cameră: o cameră apare că se încălzește doar când termostatul ei raportează
  încălzire (sau, dacă nu raportează, când releul ei e pornit). La fel în Camere, în „încălzesc acum”, în
  Instalație și în jurnal.

## 0.35.2
- **Apartamente: buton Manual.** Modul manual al termostatului (temperatură fixă, reglată cu − / + sau pe
  termostat) are acum buton propriu, cu temperatura lui; ține minte ultima temperatură aleasă, ca să poți reveni la
  ea după Confort, Plecat sau Program.

## 0.35.1
- **Apartamente: se vede modul activ.** Deasupra butoanelor apare „Acum: Program / Confort / Plecat / Oprit /
  Manual”, cu temperatura sau următoarea schimbare; butonul modului activ e evidențiat mai clar. Manual (temperatură
  aleasă de mână) nu are buton, dar acum e afișat.
- **Programul săptămânal se poate modifica doar pe modul Program.** Pe celelalte moduri e afișat estompat, cu
  butonul „Treci pe Program”.

## 0.35.0
- **Blocat oprește și termostatele camerelor.** Cum termostatele ESPHome cer singure căldură de la centrală, pe
  Blocat add-on-ul le oprește pe toate cele ale centralei, iar un termostat pornit între timp (de pe dispozitiv
  sau din HA) e oprit din nou în cel mult un minut, cu notificare și rând în Modificări. Evenimentele, Eco și
  încălzirea manuală nu le mai pornesc cât centrala e blocată.
- **La deblocare** fiecare cameră revine la evenimentul în curs (sau în preîncălzire), la încălzirea manuală
  pornită, altfel la Eco sau la setările ei.

## 0.34.0
- **Mod nou de centrală: Termostate.** Pentru camerele în care termostatul ESPHome își comandă singur releul și
  cere căldură de la centrală, add-on-ul nu mai comută circuitele și robinetele: setează doar termostatul fiecărei
  camere (ținta evenimentului de la ora de preîncălzire, apoi Eco-ul camerei sau setările ei de după evenimente).
  Ce se schimbă direct pe termostat nu mai e anulat de add-on (de exemplu releul P02 oprit după un minut).
- În modul Termostate, după un eveniment sau după încălzirea manuală, termostatul revine la **Eco**-ul camerei,
  dacă are unul; Eco nou setat se aplică imediat.

## 0.33.0
- **Încălzește și alte camere**: pe pagina unei camere (de exemplu P07), la Program, alegi ce evenimente contează
  (organizatorul, de exemplu `001 Serviciu plen`, sau un cuvânt din titlu) și ce alte camere se încălzesc pentru
  ele; fiecare eveniment poate avea și propriile camere. Fiecare cameră pornește la ora ei, după senzorul și
  circuitul ei, ca toate să fie la țintă la începutul evenimentului.
- Evenimentele camerelor legate există doar în add-on (nu se scriu în calendare), deci sincronizarea calendarelor
  nu le șterge.
- Organizatorul unui eveniment se citește din descrierea lui (linia `Organizator: …`).

## 0.32.3
- **Oprirea anticipată nu mai taie încălzirea unui eveniment**: încălzirea se oprește înainte de final cel mult în
  a doua jumătate a evenimentului, niciodată înainte să înceapă, și doar dacă sala a ajuns la țintă (țintă −
  `hysteresis_minus`). Pe 14.12, P07 (eveniment 08:00–10:00, 19 °C) se oprise la 07:49 cu sala la 18,1 °C, pentru că
  timpul de răcire învățat (peste 130 min) acoperea tot evenimentul.
- **Un calendar care se reîncarcă nu mai „șterge” evenimentul în desfășurare**: un eveniment care lipsește din
  calendar e considerat șters abia după 15 minute. Pe 14.12 la 09:00 calendarul P07 a fost gol 10 minute, iar
  termostatul fusese oprit până la finalul evenimentului. Dacă evenimentul reapare, termostatul primește din nou ținta lui.

## 0.32.2
- **Repară pornirea add-on-ului**: în 0.32.1 lipsea pagina apartamentelor (dosarul `static/apartment`), iar
  add-on-ul se oprea imediat la pornire cu `FileNotFoundError`.

## 0.32.1
- **Apartamente: carduri pliabile.** Pliat, fiecare apartament arată numele, accesul și o linie de stare
  (temperatura, ținta, modul, dacă încălzește); se deschide cu o atingere. **Extinde / Restrânge toate** în bara
  de sus. Ușor de parcurs pe telefon.

## 0.32.0
- **Apartamente**: tab nou în administrare pentru termostatele locatarilor (Local Tuya), separat de încălzirea
  clădirii. Fiecare apartament are codul, QR-ul și PIN-ul lui (implicit 1998).
- **Pagina locatarilor**: țintă cu − / +, modurile Program, Confort, Plecat (opțional până la o dată) și Oprit,
  programul săptămânal (7 zile × 4 perioade, scris direct pe termostat), blocarea tastelor și consumul de gaz.
- **Din administrare**: aceleași comenzi, acces Activ / Doar vizualizare / Suspendat, cod nou sau personalizat,
  schimbarea PIN-ului, pragul de îngheț (scris pe termostat; add-on-ul pornește încălzirea sub el și te anunță) și
  senzorii de gaz, arătați locatarilor doar dacă îi activezi.

## 0.31.0
- **Histerezis separat pentru pornire și oprire**: opțiunea `hysteresis` a devenit `hysteresis_minus` (pornește
  la țintă − valoare) și `hysteresis_plus` (se oprește la țintă + valoare). `hysteresis_plus` poate fi negativ,
  ca încălzirea să se oprească înainte de țintă în camerele cu inerție mare, care altfel depășesc ținta. Se
  aplică la evenimente, preîncălzire, încălzire manuală și Eco. Implicit ±0,3 °C, ca înainte; dacă ai schimbat
  `hysteresis`, setează din nou cele două valori.
- Eco pornește acum la Eco − `hysteresis_minus` (înainte: imediat sub Eco), la fel ca evenimentele.

## 0.30.0
- **Centrală blocată pentru mentenanță**: al treilea mod la Instalație → Centrale, lângă Simulare și Activ.
  Pe **Blocat**, toate circuitele centralei rămân oprite și robinetele închise, orice ar cere camerele. Dacă
  cineva o pornește din panou sau din Home Assistant, add-on-ul o oprește din nou în cel mult un minut, scrie
  asta în Modificări și trimite o notificare.
- **Mesaj de mentenanță**: textul ales la blocare (sau din detaliile centralei) apare pe pagina din codul QR a
  fiecărei camere a centralei, în locul butoanelor, și pe pagina camerei din administrare. Oaspeții nu pot
  schimba nimic cât e blocată. Fără text propriu, pagina arată „Încălzirea este oprită temporar pentru
  mentenanță.”

## 0.29.2
- **Camere arată când ajunge camera la țintă**: cât timp se preîncălzește pentru un eveniment, rândul camerei
  și pagina ei arată „întârzie: ajunge la țintă pe la 22:18” (cu portocaliu) sau „la timp, ajunge la țintă pe
  la …”, ca la Instalație.

## 0.29.1
- Pagina oaspeților: textul de sub **Numele dvs.** e mai scurt („Obligatoriu ca să porniți sau să opriți
  încălzirea.”).

## 0.29.0
- **Cine a pornit încălzirea**: fiecare cameră are în administrare secțiunea **Jurnal · cine a pornit
  încălzirea**, cu fiecare pornire și oprire și motivul ei: evenimentul, preîncălzirea, încălzirea manuală
  (cu numele celui care a pornit-o), o perioadă programată, Eco sau temperatura minimă. Sub titlul camerei,
  **Încălzește pentru …** arată motivul de acum. Opririle se scriu după 20 de minute fără motiv de încălzire.
- **Numele e obligatoriu pe pagina oaspeților**: câmpul **Numele dvs.** trebuie completat înainte de orice
  modificare. Numele se ține minte pe telefon și apare în jurnal.
- **Modificări**: coloana Telefon a devenit **Cine** (numele oaspetelui, utilizatorul HA din administrare,
  Eveniment sau Automat), iar filtrul are Pornire / Oprire încălzire.

## 0.28.0
- **Camera pe o singură pagină** în administrare: tab-urile Încălzire / Program / Acces oaspeți au devenit
  secțiunile Acum, Program, Temperaturi, Instalație și Acces oaspeți, pe aceeași pagină, fiecare cu un rezumat
  sub titlu. Centrala, circuitul, robinetul, senzorul și modul de încălzire se schimbă acum și din pagina camerei
  (secțiunea Instalație), iar Confortul e lângă Eco, la Temperaturi. Pe calculator lista e mai îngustă și
  secțiunile stau pe două coloane; pe telefon Instalație și Acces oaspeți sunt pliate.
- **„E destul de cald? Oprește încălzirea”**: cât timp camera se încălzește pentru un eveniment în desfășurare,
  pagina camerei (administrare și pagina din codul QR) arată primul butonul care oprește încălzirea până la
  finalul evenimentului sau pentru o oră. Pornește singură dacă camera scade cu 2 °C sub țintă; „Pornește din nou”
  o anulează. Apare în Modificări.
- **Linkul paginii oaspeților se deschide** din administrare (clic pe link sau **Deschide pagina**), plus
  **Copiază linkul**.

## 0.27.1
- **Bara de jos din administrare nu mai stă sub bara browserului pe telefon**: în Home Assistant, pagina
  e într-un cadru care pe telefon poate fi mai înalt decât ce arată browserul, iar bara cu Camere /
  Instalație / … ajungea sub bara de adrese. Acum pagina măsoară cât e ascuns și ridică bara, ferestrele
  de dialog și ecranele camerei și centralei deasupra lui.

## 0.27.0
- **Camerele cu eveniment apar primele** în tab-ul Camere din administrare: implicit, grupul **Cu eveniment**
  din capul listei le arată pe toate, în ordinea în care pornesc (cele în desfășurare și cele care se
  preîncălzesc primele), fiecare cu etajul ei. Restul camerelor rămân pe etaje dedesubt. Butonul **Pe etaje**
  revine la lista de dinainte, iar alegerea se păstrează cât e deschisă fereastra.

## 0.26.0
- **Termostatul camerei urmează evenimentul**: pentru centralele în modul Activ, când începe preîncălzirea
  unui eveniment, add-on-ul pune termostatul camerei pe ținta evenimentului (cu presetul Încălzire, unde
  există). Înainte, centrala încălzea, dar termostatul rămânea pe Eco (de exemplu 106: 14 °C în loc de
  21,5 °C), iar pagina camerei și lista din administrare arătau 14 °C. La finalul evenimentului camera revine
  la setările ei, ca până acum. Se face o dată pe eveniment: o modificare făcută în timpul lui rămâne.
- **Pagina camerei arată că se încălzește** și atunci când încălzește centrala (circuitul camerei e deschis
  pentru ea), nu doar când termostatul raportează „heating”.
- Temperatura de pe pagina camerei e cea după care decide încălzirea (senzorul legat în Instalație), la fel
  ca în administrare. Ținta evenimentelor afișată ține cont de confortul camerei.

## 0.25.1
- **Încălzirea manuală pornește acum și centrala**: o cameră cu încălzire manuală (de pe pagina camerei sau
  din administrare) cere căldură circuitului ei până la ținta termostatului, ca un eveniment. Înainte,
  cu centrala în modul Activ, circuitul rămânea oprit dacă camera era peste Eco (de exemplu 106: 15,5 °C,
  Eco 14 °C, manual 21 °C). Motivul apare ca „încălzire manuală” în Instalație și în Modificări.

## 0.25.0
- **Încălzire manuală din administrare**: în Camere → Încălzire, blocul **Încălzire manuală** face ce face
  pagina camerei: alegi temperatura (pas 0,1 °C) și pornești pentru 1 h, 2 h, 4 h sau până la o oră.
  Cât timp merge: schimbi temperatura, +30 min, +1 h, **Încheie** sau **Încheie la**. Poți și programa
  perioade (cel mult 4, în următoarele 24 h). Sub el scrie ce face camera la final.
- Blocul de dedesubt se numește **După evenimente și încălzire manuală**: setările la care revine camera.
  Cât timp rulează o încălzire manuală, modificările lui doar se salvează și se aplică la final.
- **Temperatura salvată are prioritate față de preset**: dacă o cameră are salvate un preset (de exemplu Eco)
  și o temperatură, la revenire se trimite presetul și apoi temperatura. Înainte, termostatul aplica ținta
  presetului lui (de exemplu 16 °C în loc de 14 °C la D01). O temperatură din administrare nu mai șterge
  presetul salvat.

## 0.24.0
- **„Între întâlniri” se numește acum Eco**: temperatura ținută într-o cameră între evenimente, setată pe fiecare
  cameră (Camere → Încălzire → Eco). Fără Eco, între evenimente centrala nu pornește pentru acea cameră.
- **Antiîngheț-ul e doar alertă**: `frost_temp` nu mai pornește centralele. O cameră sub prag apare cu roșu
  („Sub antiîngheț: 9,8 °C”) în Camere, în cardurile și detaliile centralelor și în tabelul Camere și senzori,
  cu o bandă roșie sus în Instalație, și primești o notificare (cel mult o dată la 6 h pe cameră).
- Temperatura minimă de așteptare dinaintea evenimentelor nu mai e ridicată la `frost_temp` (doar la 5 °C).
- Categoria „Doar antiîngheț” a unei camere se numește „Doar Eco (fără evenimente)”.
- Temperatura afișată pe rândul camerei e cea după care decide încălzirea (senzorul legat în Instalație).

## 0.23.1
- **Temperaturile se setează cu pasul 0,1 °C**: temperatura camerei și „Între întâlniri” din administrare, confortul
  camerei (Instalație → Camere și senzori) și testul de învățare. Valorile salvate în administrare (de exemplu
  16,3 °C) revin pe termostat așa, nu rotunjite la 0,5.
- `temp_step` (butoanele − / + de pe pagina camerei) are acum implicit 0,1. O instalare existentă își păstrează
  valoarea salvată: schimb-o în Configurare dacă vrei 0,1 și pentru oaspeți.
- Antiîngheț-ul, temperatura de așteptare și celelalte setări din Configurare acceptau deja zecimale (de exemplu 10.5).

## 0.23.0
- **Tab-ul Instalație, refăcut**, cu trei sub-tab-uri: **Centrale**, **Camere și senzori**, **Setări comune**.
- **Centrale**: câte un card pe centrală cu ce face acum într-o frază și o culoare, Simulare / Activ, o bară cu
  următoarele 24 h (preîncălzirea hașurat, evenimentele plin) și camerele ei cu temperatura. Fiecare centrală
  apărea înainte în două secțiuni (Comanda încălzirii și Centrale); acum are un singur card.
- **Detaliile unei centrale** (pe calculator sub carduri, pe telefon pe tot ecranul cu Înapoi și tab-urile
  Acum / Camere / Comandă): graficul ultimelor 24 h (se desenează singur), ora estimată de pornire pentru
  **fiecare** cameră cu eveniment (înainte doar prima), camerele și etajele ei, decizia, testul și automatizările preluate.
- **Setări comune**: setările din configurație pe carduri, cu explicații, și alegerea timp fix / oră estimată
  pentru paginile camerelor. Antiîngheț-ul peste 12 °C afișează un avertisment sus.

## 0.22.0
- **Tab-ul Camere, refăcut**: o listă pe etaje în locul tabelului cu 7 coloane. Fiecare cameră arată ce face
  acum într-o frază și o culoare (încălzește, pornește la …, așteaptă, problemă, nu se încălzește),
  temperatura → ținta de acum și următorul eveniment cu ora de preîncălzire. Patru căsuțe de sus numără și
  filtrează camerele; se poate alege etajul.
- **O cameră se deschide la clic**, pe calculator lângă listă, pe telefon pe tot ecranul (cu Înapoi), cu
  trei tab-uri: **Încălzire** (temperatura, modul, presetul, între întâlniri), **Program** (următoarele 5
  evenimente cu ora de preîncălzire, minutele de preîncălzire) și **Acces oaspeți** (cod QR, coduri, PIN,
  doar vizualizare, text la printare).
- Acțiunile pentru toate camerele sunt într-un singur meniu, **Pentru toate camerele**. Jurnalul modificărilor
  are tab-ul lui, **Modificări**, cu filtrul după acțiune care acum funcționează și numele camerelor în loc de ID.
- Pe telefon, tab-urile Camere / Instalație / Jurnal / Modificări sunt în bara de jos.
- `GET /api/rooms` întoarce în plus `events` (următoarele 5 evenimente cu oră), `circuit_on`, `category` și
  `boiler_name`.

## 0.21.1
- În administrare, presetul `away` al termostatelor se afișează **Eco** (în loc de „Plecat”), iar `home` se afișează
  **Confort** (în loc de „Acasă”).

## 0.21.0
- **Fiecare cameră e legată implicit de centrala etajului ei**, deci centrala pornește când o cameră de pe etajul ei
  are eveniment (preîncălzirea fiecărei camere pornește la ora estimată pentru ea). Implicit: Parter → etajul
  `parter`, Etaj 1 → `etaj1`, Demisol → `demisol`, iar Sala Plen încălzește camerele Sala Mare și P07 (care sunt
  pe etajul Parter). Etajele apartamentelor nu au centrală.
- **Etajele fiecărei centrale se aleg din interfață**: Instalație → Centrale → **Alege etajele**. Un etaj aparține
  unei singure centrale. Alegerea făcută pe o cameră (Instalație → Camere → Setări) rămâne prioritară; dacă alegi
  doar centrala, circuitul ghicit e al ei.
- **Senzorul de temperatură se alege pentru orice cameră**, din Instalație → Camere → Setări → Senzor de
  temperatură. Lista arată valoarea curentă a fiecărui senzor și include și termostatele camerelor (citirea lor).
- **Ghicirea senzorului e mai sigură**: senzorii centralelor (tur, retur, consemn) și senzorul de exterior nu mai sunt
  ghiciți ca temperatură a camerei (camera 101 avea în zonă senzorii centralei Etaj 1), un senzor care raportează o
  valoare e preferat unuia mort, iar unul cu numele camerei e preferat (Sala Mare: `sensor.sala_mare_temperature`,
  nu senzorul din cușca tobelor).

## 0.20.0
- **Temperatura între întâlniri, pe cameră.** În Camere → Setările camerei, controlul nou **Între întâlniri** (− / +,
  **Fără**) setează temperatura pe care circuitul o ține în cameră când nu are eveniment. Se aplică după antiîngheț,
  iar dintre ea și minimul de așteptare câștigă valoarea mai mare. În timpul unui eveniment contează ținta
  evenimentului. Estimările pornesc de la această temperatură, iar rulările de menținere nu sunt învățate ca viteză
  de încălzire. Camerele fără circuit arată că valoarea nu are efect până sunt legate.
- **Sclipirile din cloud-ul Ariston nu mai rup rulările.** După o comandă, integrarea arată câteva secunde starea veche
  (01.12, 09:14: Winter, Summer 3 s mai târziu, Winter din nou). O schimbare se confirmă în jurnal doar după ce a
  ținut 2 minute; o schimbare anulată mai repede e ignorată, iar rularea își păstrează ora de început.

## 0.19.0
- **Instalație → Camere e o listă compactă**: fiecare cameră arată doar numele, ținta de confort și temperatura de
  acum. **Setări** deschide centrala, circuitul, robinetul, senzorul, tipul de încălzire și confortul.
- **Căutare și filtre** deasupra listei: **Circuit pornit** (implicit), **Toate**, **Fără circuit**, **Cu probleme**,
  fiecare cu numărul de camere. Căutarea ignoră diacriticele și găsește și după centrală, circuit, robinet și senzor.
- Filtrul, căutarea și camerele deschise se păstrează la reîncărcarea paginii.

## 0.18.1
- **Un calendar care nu poate fi citit nu mai oprește încălzirea.** Pe 28.11 la 13:50, un calendar reîncărcat a fost
  `unavailable` o secundă; add-on-ul l-a citit exact atunci, n-a găsit niciun eveniment, a încheiat preîncălzirea și
  a închis circuitul 10 minute. Acum, cât timp calendarul e `unavailable`/`unknown` sau citirea dă eroare, camera își
  păstrează ultimul program citit. Un calendar citit și gol rămâne gol.
- **O preîncălzire lentă e învățată.** Pragul de 0,25 °C/h se aplică doar rulărilor vechi, salvate fără motiv. O
  rulare deschisă pentru preîncălzire, eveniment sau test arată cât de repede se încălzește camera cu adevărat, chiar
  dacă e lentă (28.11: 0,13 °C/h între 11:05 și 13:50).

## 0.18.0
- **Pagina de administrare se actualizează singură**, la fiecare 10 secunde pe Camere și Instalație și la 30 de
  secunde pe Jurnal încălzire, doar pe tab-ul deschis și doar cât e vizibilă. Când revii la tab, se actualizează
  imediat.
- **Se redesenează doar ce s-a schimbat**: rândurile și cardurile sunt comparate unul câte unul, iar cele modificate
  se evidențiază scurt. Restul paginii nu se atinge, deci derularea, meniurile și graficele deschise rămân.
- Un rând nu se actualizează cât timp îl folosești: un câmp atins în ultimele 15 secunde sau o valoare scrisă și
  nesalvată (o notă, o preîncălzire, automatizările bifate). După salvare se actualizează imediat.
- Rezolvat: actualizarea automată se oprea definitiv după ce schimbai un mod sau o preîncălzire (focusul rămânea pe
  câmp), iar cardurile din Comanda încălzirii nu se mai actualizau după primul clic pe un buton din ele.
- Rezolvat: filtrul din Ultimele modificări nu găsea nimic.

## 0.17.1
- **Minimul de așteptare nu mai ține sala caldă toată noaptea.** Pe 28.11, sala plen a ars 83 kWh între 00:35 și
  06:05 pentru un eveniment de la 17:00: rulările în care circuitul ținea camera la minim au fost învățate ca rampe
  (0,11 și 0,44 °C/h), viteza a scăzut la 0,44 °C/h, iar minimul a ajuns la 18,7 °C, peste temperatura la care sala
  s-a stabilizat. Cererea nu se putea stinge, deci centrala a mers mai departe.
- Viteza de încălzire se învață doar din preîncălzire, eveniment și test, nu din rulările de minim sau antiîngheț;
  rulările vechi sub 0,25 °C/h sunt ignorate.
- Minimul de așteptare nu mai urcă cu mai mult de 1 °C peste `setback_temp`.
- `setback_horizon_hours` implicit 24 → 8 h. **Instalațiile existente păstrează valoarea salvată**: schimbați-o din
  configurația add-on-ului.

## 0.17.0
- **Totul în română**: pagina de administrare (tab-urile Camere, Instalație și Jurnal încălzire), foaia de printare,
  mesajele de eroare, notificările, numele senzorilor publicați în HA, blueprint-ul watchdog, documentația și
  descrierile opțiunilor (`translations/ro.yaml`). Titlul din bara laterală HA e „Încălzire camere”. Datele și orele
  sunt în format românesc, cu virgulă zecimală.
- Pe telefon, cardurile din „Ora estimată de pornire” arată doar următorul eveniment și ora estimată; **Detalii**
  deschide restul.
- Butonul **Activ** cere confirmarea într-un dialog din pagină: `confirm()` era blocat în panoul HA și în aplicația
  mobilă, deci comanda nu putea fi activată de acolo.

## 0.16.1
- **Plant and Heating log on phones**: the tables become cards with a label on each value, selects and inputs are full
  width with 16 px text (no zoom on iPhone), the boiler cards stack, buttons are bigger, and charts size to the screen.
- The "Last 24 h" chart no longer squeezes the circuit's text into a narrow column.
- Closed circuits show a grey dot instead of an orange one; the τ column is called "Cooling τ".

## 0.16.0
- **Early stop**: heating stops before an event ends, as long as the room loses at most `coast_drop` °C (from its τ).
- **Dynamic setback**: before an event within `setback_horizon_hours`, rooms are kept above the lowest temperature
  from which preheating fits in `max_preheat_hours`; otherwise only frost protection.
- **On track / late** while preheating, with one notification per late event.
- **Forecast** (`weather_entity`): estimates and setback floors use the forecast of each preheat window.
- **Estimated start on the room pages**: one switch makes preconditioning use each room's estimated lead.
- **HA sensors** `sensor.heating_<circuit>_next_start` and `sensor.heating_<circuit>_decision`.
- **Notifications** (`notify_service`, else persistent notifications): late preheating, a circuit that did not switch,
  a stopped test, offline room sensors.
- **Tests A then B** scheduled from the Heating control card; runs during a test are noted "Test A" / "Test B".
- **Charts**: last 24 h per circuit and per run in the Heating log.
- **Watchdog blueprint**: fallback automations when the heartbeat is missing after a Home Assistant restart.
- New options: `coast_drop`, `max_coast_minutes`, `max_preheat_hours`, `setback_horizon_hours`, `late_margin_minutes`,
  `weather_entity`, `notify_service`.

## 0.15.0
- **Heating control** on the Plant tab, one card per boiler, **Shadow** (default, shows what it would do) or
  **Active** (switches the circuit: preset Winter / Summer). A circuit opens for the preheat window from the
  start estimate, while an event runs in one of its rooms (hysteresis around the target) and for frost protection;
  at most one switch every `min_switch_minutes`. Room valves follow their room.
- **Takeover automations** per boiler: Active turns them off, Shadow turns them back on. If one is turned on
  while the boiler is Active, the add-on goes back to Shadow instead of fighting it.
- **Heartbeat** `sensor.heating_controller_heartbeat` every minute, and the **watchdog blueprint**
  `heating_watchdog.yaml`: no heartbeat for 15 minutes turns the takeover automations back on and notifies.
- New options: `frost_temp` (10 °C), `hysteresis` (0.3 °C), `min_switch_minutes` (10).
- Admin API: `GET /api/control`, `POST /api/control/boilers/{boiler}`.

## 0.14.0
- Only the **first circuit of each boiler** is used, under the entity ids renamed in HA: `climate.zone1` →
  `climate.sala_plen1`, `climate.zone2` → `climate.parter1`, `climate.etaj_1` → `climate.etaj1`,
  `climate.ariston_b4bfe94a5d38_1` → `climate.demisol1`.
- On start, `/data/topology.json` drops the second and third circuits seeded by 0.12 and moves room links to the new ids.
  Logged samples, heating runs and estimates in `/data/heating.db` move to the new ids too.
- Circuits are shown under their name in HA (a name set in the entity registry wins) in the Plant tab and the start
  estimates.

## 0.13.0
- **Start estimates** at the top of the Plant tab, one row per circuit. Each row shows the room that needs heat
  first, its next event and the estimated start, with the calculation spelled out: dead time, heating rate, share
  of the boiler when other circuits heat at the same time, and margin. It also shows the room temperature now and
  predicted at the start, how many runs the estimate rests on, and the fixed lead time used today for comparison.
  Rooms with events but no circuit are listed.
- The model is learned from the heat runs (dead time and rate per room, rate scaled to one circuit alone on its
  boiler, following the outdoor temperature once there is enough spread) and the cool runs (τ). Without runs it
  uses 40 min and 1.5 °C/h.
- **Estimates vs what happened** on the Heating log tab: the last estimate before each event's estimated start,
  then when the circuit really opened, the room temperature at the event start and when the target was reached.
  Stored in the `estimates` table of `/data/heating.db`.
- Admin API: `GET /api/estimates`, `GET /api/estimates/history`.
- Shown only: preconditioning still uses the fixed lead time.

## 0.12.0
- **Plant tab** on the admin page: the boilers with their circuits live (open/closed, preset, heat request), and a
  table linking each room to its boiler circuit, valve and temperature sensor, with a heating choice (calendar events,
  frost protection only, not heated) and a comfort temperature. Unset values are guessed from the room's Area.
  Saved in `/data/topology.json`; changes appear in Recent changes.
- **Heating log**: room and outdoor temperatures, circuits and valves are recorded in `/data/heating.db` (SQLite,
  on change and at least every 10 minutes, kept 120 days, then as 15-minute averages). Each heating run of a circuit
  is measured per room (dead time, heating rate, time to comfort, open circuits on the boiler, outdoor temperature),
  and each cooling run of 2 h or more gives the room's time constant τ. The **Heating log** tab lists the runs and
  takes a note per run.
- Admin API: `GET /api/plant`, `POST /api/plant/rooms/{room}`, `GET /api/sessions`, `POST /api/sessions/{id}/note`,
  `GET /api/samples`.
- No change to preconditioning, holds or the room pages.

## 0.11.0
- **Lead time 120 min for all rooms** out of the box. New admin button **Lead time: all rooms** sets one value for
  every room (it replaces any single-room value); the per-room field still overrides it. Lead-time helpers in HA and
  the `default_lead_minutes` / `lead_time_label` options are no longer used.
- **Print text** under each QR code is now yours to set: **Print text: all rooms** (default "Scanează- Termostat")
  or per room with **Edit** in the QR code column. Saved in `/data/room_settings.json`.

## 0.10.0
- **Lead time per room on the admin page.** The "Calendar & lead time" column has a "Start … min before events"
  field (0 to 600 min) and a Reset button. Preconditioning, the room page and `sensor.<room>_next_precondition`
  use it right away; it is saved in `/data/room_settings.json` and logged in Recent changes.
- Calendar events no longer set the lead time: a `precondition:` line in an event description is ignored.
  Rooms without an admin value keep using their lead-time entity, then the `default_lead_minutes` option (45 min).
- A room without a lead-time entity is no longer flagged as an issue.

## 0.9.4
- The heating glow, flame and "Încălzire" label (room page and admin) now appear only while the thermostat
  reports `hvac_action: heating`. Heat mode, the Încălzire preset or a running timer alone no longer show it.

## 0.9.3
- Starting manual heating from the room page (1 h / 2 h / 4 h or "Sau până la … Pornește") now also switches the
  thermostat to the Încălzire preset (`home`), and to Heat if it was off, not only the timer. Planned periods do the same
  and then set their own temperature.

## 0.9.2
- The heating look (warm glow, flame, "Încălzire" label, admin badge) is shown whenever Încălzire / manual heating
  is on, even if the thermostat reports its valve as idle at that moment.

## 0.9.1
- Thermostats that don't report whether they are heating (no `hvac_action`, common on TRVs): the room page no longer
  says "Temperatură atinsă". Heating (and the warm glow, also on the admin page) is shown while Încălzire/manual heating
  is on or the room is below target; with Eco active it says "Eco", otherwise "Pornit".
- If the thermostat reports no room temperature, a temperature sensor in the same area is used for "Acum"
  (or set `temperature:` per room in rooms.yaml).

## 0.9.0
- **View only** per room (switch in the PIN column of the admin page) and **View only: all rooms** at the top.
  Guests still see the room page (temperature, heating, events) but every control is hidden and the server
  refuses any change from the room page. The admin page can still change everything. New filter "View only".

## 0.8.1
- Visual "heating on" effect. Room page: the thermostat card glows warm, the dial arc pulses and the flame flickers
  while the thermostat is heating. Admin page: heating rooms get an orange stripe and tint, a flickering flame next to
  the name and an orange "Heating" badge; on phones the room card glows. Animations stop if the phone asks for reduced motion.

## 0.8.0
- Admin page: two clear columns. **Thermostat now** (read-only live state: mode, preset, target, room temperature,
  heating/idle, guest manual heating, effective range and whether the thermostat itself limits it) and
  **Room settings** (the controls: saved settings, applied now and restored after events). It also says when the
  thermostat currently differs from the saved settings.
- Changing one room setting no longer copies the live state into the others (e.g. during guest heating).
- Default `min_temp` is now 16 °C. Existing installs keep their saved value: change `min_temp` in the add-on Configuration.

## 0.7.1
- When manual heating ends (timer or **Încheie**), the thermostat switches to the **Eco** preset (`away`).
  Rooms whose thermostat has no such preset go back to their admin-page settings, as before.
  Option `manual_end: room_settings` keeps the old behaviour everywhere. Calendar events still end with the room settings.

## 0.7.0
- Room page: guests can no longer turn a thermostat off. Instead of the mode buttons there are two preset buttons:
  **Încălzire** (the thermostat's `home` preset, starts manual heating with its timer) and **Eco** (`away` preset,
  ends manual heating). Both switch an "off" thermostat on. Presets are set with `guest_preset_heat` / `guest_preset_eco`.
- Turning a thermostat off is only possible from the admin page (also when `allow_mode_change` is on).
- Manual heating texts say "ends" instead of "turns off": at the end the room goes back to its admin-page settings.

## 0.6.4
- Admin page (desktop): the title bar with the buttons, the search/filters and the table header stay at the top while scrolling.

## 0.6.3
- Admin page: a **Preset** menu next to the mode for thermostats that expose presets (away, eco, comfort, …).
- The chosen preset is part of the room settings: after events and timers the thermostat goes back to that mode
  and preset (e.g. Heat · Away). Setting a temperature on the admin page replaces the remembered preset.

## 0.6.2
- QR codes on the print sheet are exactly 4 × 4 cm (print at 100% / "Actual size").
- **Print all QR codes** opens the sheet and the print dialog at once; rooms sorted by floor and name.
- **Print shown (n)** prints only the rooms matching the current search/filter. Clicking a room's QR prints just that room.

## 0.6.1
- Fix: QR codes on the print sheet could not be scanned. The sheet shrank the code without scaling it, so
  only its top-left part was printed. Codes now scale to their box, have the standard white quiet zone and a
  white background (also in dark mode). Reprint any sheets printed before.

## 0.6.0
- QR links are now readable by default, built from the floor and the room name:
  `…/room/demisol-d01-sala-repetitii-inchinare` (accents removed, lower case, unique per room).
  QR codes printed earlier keep working until you replace that room's code. Reprint to get the new links.
- The readable code is fixed when a room is first seen, so renaming an area in HA does not break the sticker.
  **Readable code** on the admin page rebuilds it from the current name.
- Readable links can be guessed by anyone who knows the room name: the admin page flags rooms without a PIN.
  Option `readable_codes: false` goes back to random codes.

## 0.5.1
- Admin page on phones (HA app): one card per room with large − / + buttons and the mode menu up front,
  a "Details" button for thermostat, calendar, next event, QR code and PIN/code actions, a sticky search
  bar with swipeable filters, compact "Recent changes", and dialogs as bottom sheets.

## 0.5.0
- The temperature and mode set on the admin page become the room's settings. After every manual period,
  planned period and calendar event (also when an event is deleted while it runs) the thermostat goes back to them.
  Shown per room as "After events & timers: …".
- Rooms without admin settings: off or setback, as before (`hold_end_action`). New option `restore_after_events` (on).
- Changing the temperature on the admin page no longer switches an "off" thermostat on; use the mode menu.

## 0.4.2
- Admin page: set each room's target temperature (− / +) and climate mode (Off, Heat, …) right in the room list.
  Staff changes have no rate limit and no auto-off timer; they are logged as "admin" in Recent changes.
  Guests still cannot change the mode unless `allow_mode_change` is on.

## 0.4.1
- Admin page: search box (room name, floor, room id, code, thermostat or calendar entity; accents ignored,
  so "sala tehnica" finds "Sala tehnică") and filters: Heating on, Manual / planned, Event in 24 h,
  PIN on, No PIN, Problems. Recent changes follow the same filter.
- Admin page shows "Manual until HH:MM" and planned periods per room, and readable manual-heating entries in Recent changes.

## 0.4.0
- Manual heating from the room page: start for 1 h / 2 h / 4 h or until a chosen hour; it turns itself off
  after 2 h by default. While on: +30 min, +1 h, turn off at another hour, or turn off now.
- Changing the temperature on the page starts manual heating (and turns on a thermostat that was off).
- Plan a period (from–until, own temperature) within the next 24 h; listed on the room page and the Program page.
- New options: `hold_default_minutes`, `hold_max_hours`, `hold_end_action` (off / setback), `setback_temp`.
  Heating is never turned off while a calendar event is preconditioning or running in that room.

## 0.3.1
- Browsers and the HA app now always load the current admin and room-page scripts after an update
  (versioned asset URLs, revalidated static files). Before, an old cached script could hide new buttons.

## 0.3.0
- Custom QR code per room: on the admin page, **Custom code** sets the room link to `<public_url>/camera/<your code>`
  (4-64 letters, digits, - or _; unique; case-insensitive check). **New random code** goes back to a random one.

## 0.2.1
- Admin page: Set PIN, PIN for all rooms, Remove PIN and New QR code now use an in-page dialog.
  Browser pop-ups are blocked inside the HA panel and the HA mobile app, so those buttons did nothing before.

## 0.2.0
- All guest pages and APIs live under `base_path` (default `/camera`), so they can be published on the
  same domain and port as HA: `https://ha.example.ro/camera/<code>`. **QR codes change format: reprint them.**
- Optional per-room PIN, set or removed on the admin page (or one PIN for all rooms), with lockout after
  wrong attempts and a remembered unlock per phone.
- Docs: routing `/camera/` through the NGINX SSL proxy add-on or a Cloudflare Tunnel.

## 0.1.0
- First version: per-room guest page opened by QR code (Romanian by default, English switch, light/dark),
  live temperature over Server-Sent Events, setpoint control with limits and rate limiting,
  room schedule from HA calendars with precondition start times, admin page in HA with QR codes,
  token rotation, printable QR sheet and audit log, `sensor.<room>_next_precondition` for automations.
