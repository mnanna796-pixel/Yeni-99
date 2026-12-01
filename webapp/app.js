const tg = window.Telegram.WebApp;
tg.expand(); // Ekranı tam doldur

const user = tg.initDataUnsafe?.user;
const userId = user ? user.id : null;

// İstifadəçinin balansını gətir
fetch(`/api/balance/${userId}`)
    .then(res => res.json())
    .then(data => {
        document.getElementById('balance').innerText = data.balance;
    });

// Məhsulları yüklə
function loadProducts(category) {
    fetch(`/api/products/${category}`)
        .then(res => res.json())
        .then(data => {
            const list = document.getElementById('product-list');
            list.innerHTML = '';
            data.forEach(prod => {
                const card = document.createElement('div');
                card.className = 'card';
                card.innerHTML = `
                    <h3>${prod.name}</h3>
                    <p>${prod.price} Coin</p>
                    <button class="buy-btn" onclick="buyProduct(${prod.id}, ${prod.price})">Al</button>
                `;
                list.appendChild(card);
            });
        });
}

// Məhsul al
function buyProduct(id, price) {
    tg.showConfirm(`Bu məhsulu ${price} Coin-ə almaq istəyirsiniz?`, (ok) => {
        if (ok) {
            fetch('/api/buy', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({user_id: userId, product_id: id, price: price})
            })
            .then(res => res.json())
            .then(res => {
                tg.showAlert(res.message);
                if (res.status === 'ok') {
                    // Balansı yenilə
                    document.getElementById('balance').innerText = res.new_balance;
                }
            });
        }
    });
}
