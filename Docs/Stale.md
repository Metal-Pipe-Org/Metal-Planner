---
pierwszy_prog: 25
czas_na_odpowiedz_dni: 7
---
# Scope
Mechanizm, który rozpoznaje, kiedy zgłoszenia są stale, oznacza je i coś z nimi robi.

# Design
> [!tip] Intencja
> Nie chodzi o budowanie deadline'ów.
> Chodzi o porządkowanie zgłoszeń i przypominanie nam: „Hej, zajmujesz się metalem, ale o tej sprawie zapomniałeś”.

## Zgłoszenia

### Kiedy zgłoszenie dostaje etykietę `stale`?
Kiedy liczba zgłoszeń zamkniętych w repo jako *completed* od ostatniej aktywności w tym zgłoszeniu przekroczy pierwszy próg (`= this.pierwszy_prog` zgłoszeń, zob. Wartości).

### Co liczy się jako aktywność w zgłoszeniu?
1. Założenie zgłoszenia.
2. Komentarz człowieka.
3. PR, który wskazuje na zgłoszenie:
	- liczy się tylko PR, który faktycznie nad zgłoszeniem pracuje (ma Closes albo Refs),
    - dopóki taki PR jest otwarty, licznik stoi,
    - aktywnością jest też scalenie tego PR-a (moment, gdy zgłoszenie dostaje „merged - is it ok?”).
4. Ponowne otwarcie przez człowieka.

### Co się dzieje, gdy zgłoszenie dostanie etykietę?
Pojawia się komunikat, który pinguje @assignees (gdy ich nie ma, autora zgłoszenia) i wyjaśnia, dlaczego etykieta została dodana i co zrobić dalej.

### Co zrobić dalej?
Zdecydować, czy zgłoszenie zostaje otwarte, czyli czy jest aktualne i ma wystarczająco wysoki priorytet. Jeżeli nie, zamknąć je, potencjalnie z etykietą `to revisit`.

W każdym przypadku decyzję trzeba uzasadnić w komentarzu.

### Co, jeśli nikt nie zareaguje?
Jeżeli po komunikacie zgłoszenie na tej samej zasadzie przekroczy drugi próg (`= this.pierwszy_prog * 2` zgłoszeń) i minie gwarantowany czas na odniesienie się do komunikatu (`= this.czas_na_odpowiedz_dni` dni), zamyka się automatycznie z wyjaśnieniem, dlaczego tak się stało.

## PR-y
%%unchanged and undocumented for now%%

# Wartości
| Wartość                                            | Ile                                         |
| -------------------------------------------------- | ------------------------------------------- |
| Pierwszy próg                                      | `= this.pierwszy_prog` zamkniętych zgłoszeń |
| Drugi próg                                         | pierwszy × 2 (`= this.pierwszy_prog * 2`)   |
| Gwarantowany czas na odniesienie się do komunikatu | `= this.czas_na_odpowiedz_dni` dni          |