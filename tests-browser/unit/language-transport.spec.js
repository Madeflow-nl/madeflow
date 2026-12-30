const {test, expect} = require('@playwright/test');
test.beforeEach(async ({page}) => {
    await page.goto('/');
    await page.evaluate(async () => { window.saveLanguage = (await import('/static/js/language-transport.js')).saveLanguagePreference; });
});

test('same-origin POST met CSRF en expliciete bevestiging', async ({page}) => {
    let request;
    await page.route('**/taal/', route => {
        request=route.request();
        return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({language:'fr',next:'/products/?page=2'})});
    });
    const result=await page.evaluate(()=>window.saveLanguage('fr','/products/?page=2','csrf-token'));
    expect(result).toEqual({language:'fr',next:'/products/?page=2'});
    expect(request.method()).toBe('POST');
    expect(request.headers()['x-csrftoken']).toBe('csrf-token');
    expect(request.headers().accept).toBe('application/json');
    expect(new URLSearchParams(request.postData()).get('next')).toBe('/products/?page=2');
});

for(const [name,status,type,body,headers] of [
    ['loginredirect',302,'text/html','',{location:'/login/'}],
    ['forbidden',403,'application/json','{}',{}],
    ['HTML200',200,'text/html','<html>login</html>',{}],
    ['kapotte JSON',200,'application/json','{',{}],
    ['andere taal',200,'application/json','{"language":"de","next":"/"}',{}],
    ['externe terugkeer',200,'application/json','{"language":"fr","next":"https://evil.example/"}',{}],
]) test(name+' is geen opslagbevestiging',async({page})=>{
    await page.route('**/taal/',route=>route.fulfill({status,contentType:type,body,headers}));
    const failed=await page.evaluate(()=>window.saveLanguage('fr','/','csrf-token').then(()=>false,()=>true));
    expect(failed).toBe(true);
});

test('ontbrekende CSRF en netwerkfout blijven fouten',async({page})=>{
    let requests=0;
    await page.route('**/taal/',route=>{requests++;return route.abort();});
    const result=await page.evaluate(async()=>{
        const outcomes=[];
        for(const token of ['', 'csrf-token']) outcomes.push(await window.saveLanguage('fr','/',token).then(()=>false,()=>true));
        return outcomes;
    });
    expect(result).toEqual([true,true]); expect(requests).toBe(1);
});
