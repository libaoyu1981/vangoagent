package cn.iocoder.yudao.module.mdm.service.nonoilproduct;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo.NonOilProductImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo.NonOilProductImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo.NonOilProductPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo.NonOilProductSaveReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.nonoilproduct.NonOilProductDO;

import jakarta.validation.Valid;
import java.util.List;

public interface NonOilProductService {

    Long createNonOilProduct(@Valid NonOilProductSaveReqVO createReqVO);

    void updateNonOilProduct(@Valid NonOilProductSaveReqVO updateReqVO);

    void deleteNonOilProduct(Long id);

    void deleteNonOilProductList(List<Long> ids);

    NonOilProductDO getNonOilProduct(Long id);

    PageResult<NonOilProductDO> getNonOilProductPage(NonOilProductPageReqVO pageReqVO);

    List<NonOilProductDO> getNonOilProductSimpleList();

    NonOilProductImportRespVO importNonOilProductList(List<NonOilProductImportExcelVO> importList, boolean updateSupport);

}
