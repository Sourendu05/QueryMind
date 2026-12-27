from app.redact import clean_text, remove_literals


def test_sql_values_are_removed_and_names_stay():
    sql = "SELECT * FROM t1 WHERE a = 'O''Brien' AND b = 42 AND c = $1 -- key=abc\n AND u = sp08_app"
    assert remove_literals(sql) == "SELECT * FROM t1 WHERE a = ? AND b = ? AND c = ?  \n AND u = sp08_app"


def test_cut_off_or_hidden_sql_values_are_removed():
    for sql in ["x = 'secret cut of", "x = $$secret$$", r"x = E'a\'secret'",
                "x = 1 /* secret", r"x = 'a\' AND y = 'secret'", "x = 0x5ec2e7"]:
        cleaned = remove_literals(sql)
        assert "secret" not in cleaned and "5ec" not in cleaned, cleaned


def test_apostrophes_do_not_cut_a_sentence_short():
    question = "Finding a customer's orders is slow"
    assert clean_text(question) == question
    assert clean_text("why can't page 2 load for o'brien@x.com") == "why can't page ? load for ?"
    assert clean_text("user 'O'Brien' and \"Asha\" see 'half a secret") == "user ? and ? see ?"
