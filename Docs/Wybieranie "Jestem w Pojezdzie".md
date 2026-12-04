# Scope
Mechanizm wybrania przez użytkownika w którym pojeździe jest jak chce użyć trybu [[Jestem w Pojezdzie]]
# Design
Ma być to wygodne i dokładne
Zawsze bierze TERAZ jako godzine: [[Wybieranie Godziny]]

- Pole wyszukiwania w które można wpisać (można nawet parę na raz):
	- Kierunek
	- Linię
	- NR boczny
	- Przystanek (pojazdy w poblizu tego przystanku)
- Aplikacja informuje czytelnie i zwiezle jak rozpoznala wpisane wyszukiwanie
- Wpływ lokalizacji na pokazywane propozycje
- Priorytet mają propozycje:
	- Zgodne z rozkładem
	- Zgodne z danymi o pojazdach
- Jezeli jest mało "trafnych propozycji" pokazujemy wyróżnione "fikcyjne opcje"
	- Przykład: Ktoś wpisze "16 Biskupin i jest przy pl. grumwaldzkim, to nawet jak nie ma tam 16tek, to pokazujemu mu 16 Biskupin pl. Grumwaldzkiego jakby tam była
- Pole wyników pokazujące pojazdy w kolejności "trafności"
	- Kliknięcie któregoś z nich potwierdza wybór
- Prezentowane wyniki sa rowniez rysowane na mapie
# Notes
Wsparcie tylko dla autobusów i tramwajów!
Na czas wdrożenia, dostęp do starego formularza
Numer boczny dojdzie jak bedzie feasible