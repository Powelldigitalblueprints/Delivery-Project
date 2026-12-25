from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.customers.schemas import AddressUpdate
from app.modules.money.service import RiderCodState


def test_cod_cap_includes_incoming_order():
    s=RiderCodState(uuid4(),90000,100000,50000,False,30,0)
    assert s.eligible_for(50000)[0] is False
    assert s.eligible_for(10000)[0] is True

def test_address_is_default_null_rejected():
    with pytest.raises(ValidationError):
        AddressUpdate(is_default=None)
    assert AddressUpdate().is_default is None
