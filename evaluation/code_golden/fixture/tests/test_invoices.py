from app.invoices import render_invoice


def test_render_invoice_names_the_user():
    assert render_invoice("ada") == "invoice for ada"
