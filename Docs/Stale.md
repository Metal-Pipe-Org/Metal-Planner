# Scope
Mechanizm rozpoznawania kiedy zgłoszenia są stale, zeznaczania tego i robienia czegoś z nimi.
# Design
> [!tip] Intencja
> Nie chodzi o budowanie deadline'ów
> Chodzi o porządkowanie zgłoszeń i przypominanie nam "Hej, zajmujesz się metalem, ale o tej sprawie zapomniałeś".
## Zgloszenia
Kiedy dostaje etykiete stale: Kiedy ilosc zamykanietych gloszen (jako completed) w repo od ostatniej aktywnosci przy tym konkretnym zgloszeniu przekroczy pewien prog
Co liczymy jako ostatnio aktywnosc w zgloszeniu:
- założenie zgłoszenia,
   - komentarz człowieka,
   - PR, który wskazuje na zgłoszenie albo jest do niego podpięty ręcznie,
   - ponowne otwarcie przez człowieka.
Co jak dostanie etykiete stale: Komunikat pingujacy @assaignees (w przypadku ich braku @owner), wyjasniajacy dlaczego ta etykieta zostala dodana i co zrobic dalej.
Co zrobic dalej: Zdecydowac czy ten issue dalej pozostaje otwarty (czy jest aktualny i wystarczajco wysokim priorytetem). Jezeli nie, zamknac potencjalnie dajac etykiete "to revisit"
W kazdym przypadku nalezy uzasadnic decyzje w komentarzu
Jezeli po komunikacie zgloszenie przekroczy na tej samej zasadzie jeszcze drugi prog, oraz minie X czasu, jest ono automatycznie zamykane z wyjasnieniem dlaczego tak sie stalo
## PRy
%%unchanged and undocumented for now%%
# Wartosci:
Pierwszy prog: 25 zamknietych zgloszen
Drugi prog: pierwszy razy 2
Gwarantowany czas na odniesnienie sie do komunikatu: 7 dni